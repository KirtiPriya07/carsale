"""Text mode on the OpenAI Agents SDK (library-first, ADR-0028): fallback when voice is unavailable, and the target of
the red-team evals. Same prompt, same ToolRegistry, same guards and UI actions as voice; the SDK owns the tool loop.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import TYPE_CHECKING, Any

import structlog
from agents import Agent, FunctionTool, ModelSettings, RunConfig, Runner, Tool
from agents.models.openai_provider import OpenAIProvider
from agents.tool_context import ToolContext as AgentsToolContext

from app.core.config import get_settings
from app.guard import policy
from app.protocol.ui import AssistantMessage
from app.realtime.config import tenant_instructions
from app.tools import catalog_tools  # noqa: F401  (registers tools)
from app.tools.base import _clean_schema, registry
from app.usage.ledger import Usage, new_id, record

if TYPE_CHECKING:
    from app.realtime.runtime import SessionRuntime

log = structlog.get_logger()

TEXT_ADDENDUM = (
    "\n\n# Text chat\nThe buyer is typing, not speaking. Reply in plain text: NO markdown, NO asterisks, NO numbered "
    "or bulleted lists. 1-3 short sentences. Mention at most two cars and point to the screen for the rest."
)
_MARKDOWN = re.compile(r"(\*\*|__|`|^#{1,6}\s+|^\s*[-*]\s+|^\s*\d+\.\s+)", re.MULTILINE)


def plain(text: str) -> str:
    """Defensive: models occasionally emit markdown despite instructions; chat bubbles render plain text."""
    return _MARKDOWN.sub("", text).strip()


WELCOME_BACK = "Welcome back. We can pick up where we left off."

GREETING = (
    "Hi, I'm {persona}, your car specialist at {retailer}. I can search our stock and put cars on your screen "
    "while we chat. Who am I speaking with?"
)


def _tools(rt: SessionRuntime) -> list[Tool]:
    """One FunctionTool per registry tool. Execution goes through SessionRuntime.execute_tool, so validation,
    UI actions, conflict rule, demand gaps, event log and persistence are identical to voice mode."""
    out: list[Tool] = []
    for spec in registry._tools.values():  # noqa: SLF001 - same package; registry exposes names + defs only

        async def invoke(ctx: AgentsToolContext[Any], args_json: str, _name: str = spec.name) -> str:
            result = await rt.execute_tool(ctx.tool_call_id or new_id("call"), _name, args_json)
            return json.dumps(result, ensure_ascii=False)

        out.append(FunctionTool(
            name=spec.name, description=spec.description,
            params_json_schema=_clean_schema(spec.args_model.model_json_schema()),
            on_invoke_tool=invoke, strict_json_schema=False))  # our schemas have optional/default fields
    return out


def build_agent(rt: SessionRuntime) -> Agent[Any]:
    s = get_settings()
    return Agent(
        name=rt.agg.tenant.get("persona", {}).get("name", "Ava"),
        # the screen goes last, after the cacheable prefix: it changes from turn to turn
        instructions=f"{tenant_instructions(rt.agg.tenant, rt.resume_context)}{TEXT_ADDENDUM}\n\n{rt.screen_note()}",
        tools=_tools(rt), model=s.openai_text_fallback_model,
        model_settings=ModelSettings(temperature=0.4, max_tokens=400))


def greeting(rt: SessionRuntime) -> str:
    return GREETING.format(persona=rt.agg.tenant.get("persona", {}).get("name", "Ava"),
                           retailer=rt.agg.tenant.get("name", "our dealership"))


PRICE_FALLBACK = "Sorry, I nearly quoted a wrong figure there. The prices shown on screen are the correct ones."
_SENTENCE_END = re.compile(r"[.!?](?=\s)")


HISTORY_ITEMS = 24  # bounded history (context discipline)


def recent(history: list[Any]) -> list[Any]:
    """The latest history, always starting at a buyer message: a cut in the middle of a turn leaves a tool result
    without its call, which the provider rejects on this and every later turn."""
    starts = [i for i, item in enumerate(history) if item.get("role") == "user"]
    if not starts:
        return []
    return history[next((i for i in starts if i >= len(history) - HISTORY_ITEMS), starts[-1]):]


async def chat_turn(rt: SessionRuntime, user_text: str) -> str:
    """One text turn, one at a time per conversation: two quick messages are answered in order, never in parallel."""
    async with rt.turn_lock:
        return await _turn(rt, user_text)


async def _turn(rt: SessionRuntime, user_text: str) -> str:
    """Guard (blocking) -> Agents SDK loop with our tools -> reply streamed to the UI sentence by sentence, each one
    price-checked BEFORE it is shown -> logged."""
    sid = rt.agg.session_id
    if rt.ending:
        return policy.CANNED_END
    rt.turn += 1
    rt.tool_trace.clear()
    rt.last_guard = None
    rt._note_intents(user_text)  # noqa: SLF001
    await rt.log("user_utterance", {"text": user_text, "mode": "text"})
    rt._captions.append({"role": "user", "text": user_text})  # noqa: SLF001
    allowed, canned = await rt.guard_user_text(user_text, "text")
    if not allowed or canned:
        reply = canned or policy.CANNED_END
        if rt.ending:
            return reply
        await _say(rt, reply)
        return reply

    mid = uuid.uuid4().hex
    try:
        reply, history = await _answer(rt, [*rt.text_history, {"role": "user", "content": user_text}], mid)
        if bad := rt.wrong_prices(reply):
            await rt.record_violation(bad, reply)
            correction = (f"Your draft quoted {', '.join(f'£{b:,}' for b in bad)}, which does not match our data. "
                          "Answer again using only prices from tool results or the buyer.")
            reply, history = await _answer(rt, [*history, {"role": "system", "content": correction}], None)
            if rt.wrong_prices(reply):
                reply = PRICE_FALLBACK
    except Exception:  # noqa: BLE001
        log.exception("text_agent.failed", session_id=str(sid))
        reply = "Sorry, I hit a problem there. Could you say that again?"
        await _say(rt, reply, mid)
        return reply

    rt.text_history = recent(history)
    await _say(rt, reply, mid)
    await rt.ensure_handoff()  # the form must exist if the reply promises one
    await rt.ensure_reset()  # likewise "I've cleared it"
    (tokens, cost), rt.unbilled = rt.unbilled, (0, 0.0)
    if tokens:  # after the reply: reaching the cap must not swallow the answer that reached it
        await rt.spend(tokens, cost)
    return reply


async def _answer(rt: SessionRuntime, items: list[Any], stream_id: str | None) -> tuple[str, list[Any]]:
    settings = get_settings()
    await rt.load_cards()
    result = Runner.run_streamed(
        build_agent(rt), input=items, max_turns=6,
        run_config=RunConfig(
            tracing_disabled=True,  # no data sent to OpenAI's trace UI; our own event log is the record
            model_provider=OpenAIProvider(openai_client=rt.metered.openai),  # our configured client, not env vars
            model_settings=ModelSettings(temperature=0.4)))
    text, shown, held = "", 0, False
    async for event in result.stream_events():
        if event.type != "raw_response_event" or stream_id is None:
            continue
        if event.data.type == "response.created":  # a new model response: earlier text is replaced
            text, shown, held = "", 0, False
        elif event.data.type == "response.output_text.delta" and not held:
            text += event.data.delta
            ends = [m.end() for m in _SENTENCE_END.finditer(text)]
            if ends and ends[-1] > shown:
                head = plain(text[: ends[-1]])
                if rt.wrong_prices(head):
                    held = True  # nothing more is shown until the whole reply has been corrected
                else:
                    shown = ends[-1]
                    await rt.stream_message(stream_id, head)
    tokens, cost = 0, 0.0
    for resp in result.raw_responses:
        u = resp.usage
        entry = Usage(provider="openai", model=settings.openai_text_fallback_model, purpose="text",
                      response_id=resp.response_id or new_id("txt"), session_id=rt.agg.session_id,
                      input_text=u.input_tokens, output_text=u.output_tokens)
        await record(entry)
        tokens, cost = tokens + entry.total_tokens, cost + entry.cost
    rt.unbilled = (rt.unbilled[0] + tokens, rt.unbilled[1] + cost)
    reply = plain(str(result.final_output or "")) or "Sorry, could you rephrase that?"
    return reply, result.to_input_list()


async def _say(rt: SessionRuntime, text: str, message_id: str | None = None) -> None:
    mid = message_id or uuid.uuid4().hex
    rt._captions.append({"role": "assistant", "text": text})  # noqa: SLF001
    await rt.emit_ui(AssistantMessage(message_id=mid, text=text), source="agent")
    await rt.log("assistant_utterance", {"text": text, "response_id": mid, "interrupted": False}, key=f"asst:{mid}")
