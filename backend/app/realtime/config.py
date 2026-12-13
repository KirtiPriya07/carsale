"""Builds the Realtime session config (instructions, tools, audio, VAD, limits).

Everything here is set SERVER-SIDE (ADR-0002); the client never sends config. The instructions and tool list are
byte-stable per tenant + prompt version (CLAUDE.md rule 9) so they hit the cached-input price.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.core.config import BACKEND_ROOT, get_settings
from app.tools import catalog_tools  # noqa: F401  (registers tools)
from app.tools.base import registry

PROMPT_VERSION = "agent_v10"
PROMPT_DIR = BACKEND_ROOT / "app" / "prompts"
MAX_OUTPUT_TOKENS = 1000  # per response: keeps replies short (cost + conversational feel)
# Safety net behind the session profile handoff (ADR-0030): the provider drops old turns, it never summarises them.
TRUNCATION: dict[str, Any] = {"type": "retention_ratio", "retention_ratio": 0.8,
                              "token_limits": {"post_instructions": 24_000}}


@lru_cache
def instructions_for(tenant_slug: str, tenant_name: str, persona: str, policies: tuple[tuple[str, str], ...],
                     version: str = PROMPT_VERSION) -> str:
    p = dict(policies)
    template = (PROMPT_DIR / f"{version}.md").read_text(encoding="utf-8")
    return template.format(
        persona=persona, retailer=tenant_name, delivery=p.get("delivery", "Ask the team."),
        part_exchange=p.get("part_exchange", "Ask the team."), warranty=p.get("warranty", "Ask the team."),
        reservation=p.get("reservation", "Ask the team."),
    )


def tenant_instructions(tenant: dict[str, Any], resume_context: str = "") -> str:
    pol = tenant.get("policies", {})
    base = instructions_for(
        tenant["slug"], tenant["name"], tenant.get("persona", {}).get("name", "Ava"),
        tuple(sorted((k, str(v)) for k, v in pol.items() if isinstance(v, str))),
    )
    # Resume context goes AFTER the stable prefix so the cached prefix is unchanged (ADR-0020).
    return base + (f"\n\n# Returning buyer (resume)\n{resume_context}" if resume_context else "")


def turn_detection() -> dict[str, Any]:
    s = get_settings()
    detect: dict[str, Any] = (
        {"type": "server_vad", "silence_duration_ms": s.voice_silence_ms}
        if s.voice_turn_detection == "server_vad" else {"type": "semantic_vad", "eagerness": "medium"})
    # with backchannel ducking the SERVER decides what interrupts and when to reply (backchannel.py)
    server_decides = s.backchannel_ducking_enabled
    return {**detect, "create_response": not server_decides, "interrupt_response": not server_decides}


def session_config(tenant: dict[str, Any], resume_context: str = "") -> dict[str, Any]:
    s = get_settings()
    return {
        "type": "realtime",
        "model": s.openai_realtime_model,
        "instructions": tenant_instructions(tenant, resume_context),
        "output_modalities": ["audio"],
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "tools": registry.realtime_definitions(),
        "tool_choice": "auto",
        "truncation": TRUNCATION,
        "include": ["item.input_audio_transcription.logprobs"],  # how sure the transcript is (ADR-0035)
        "audio": {
            "input": {
                "noise_reduction": {"type": "far_field"},  # laptop mic at ~1m (ASSUMPTIONS A5)
                "transcription": {"model": s.openai_transcribe_model, "language": "en"},
                "turn_detection": turn_detection(),
            },
            "output": {"voice": tenant.get("persona", {}).get("voice", s.openai_realtime_voice)},
        },
    }
