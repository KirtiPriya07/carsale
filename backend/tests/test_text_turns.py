"""Text mode: typed turns run one at a time, and a wrong price is never shown."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.realtime import text_agent
from app.realtime.runtime import SessionRuntime
from tests.test_config_lock import _runtime


def _text_runtime(monkeypatch: pytest.MonkeyPatch) -> tuple[SessionRuntime, list[str]]:
    rt, _, _ = _runtime()
    rt.mode = "text"
    said: list[str] = []

    async def noop(*a: Any, **k: Any) -> None:
        return None

    async def allow(*a: Any) -> tuple[bool, None]:
        return True, None

    async def say(rt: SessionRuntime, text: str, message_id: str | None = None) -> None:
        said.append(text)

    rt.log = rt.record_violation = rt.ensure_handoff = noop  # type: ignore[method-assign, assignment]
    rt.guard_user_text = allow  # type: ignore[method-assign, assignment]
    monkeypatch.setattr(text_agent, "_say", say)
    return rt, said


async def test_two_quick_messages_are_answered_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    rt, said = _text_runtime(monkeypatch)

    async def answer(rt: SessionRuntime, items: list[Any], mid: str | None) -> tuple[str, list[Any]]:
        question = items[-1]["content"]
        await asyncio.sleep(0.02 if question == "first" else 0)
        return f"re {question}", [*items, {"role": "assistant", "content": f"re {question}"}]

    monkeypatch.setattr(text_agent, "_answer", answer)
    await asyncio.gather(rt.run_turn(text_agent.chat_turn(rt, "first")),
                         rt.run_turn(text_agent.chat_turn(rt, "second")))
    assert said == ["re first", "re second"]
    assert [i["content"] for i in rt.text_history] == ["first", "re first", "second", "re second"]


async def test_a_wrong_price_is_replaced_before_it_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    rt, said = _text_runtime(monkeypatch)
    rt.remember_numbers("19995")

    async def answer(rt: SessionRuntime, items: list[Any], mid: str | None) -> tuple[str, list[Any]]:
        return "It is £9,000.", list(items)

    monkeypatch.setattr(text_agent, "_answer", answer)
    assert await text_agent.chat_turn(rt, "price?") == text_agent.PRICE_FALLBACK
    assert said == [text_agent.PRICE_FALLBACK]
