"""Langfuse traces as one more idempotent consumer of the event bus (ADR-0019). Library-first: the official v5 SDK.

One trace per voice/text session (trace id seeded from the session id, session grouping via propagate_attributes).
Event -> observation type: tool_call -> `tool` (+ child `retriever` for the RAG fetch), guard_event -> `guardrail`,
utterances -> events. PII (phones, emails) is redacted by the SDK's `mask` hook before anything leaves the process.
Behind LANGFUSE_ENABLED: a Langfuse outage can never affect a conversation (the budget ledger is in our database).
"""

from __future__ import annotations

import re
from typing import Any

import structlog

from app.core.config import Settings, get_settings
from app.events.bus import Event

log = structlog.get_logger()
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d\s().-]{7,}\d)(?!\d)")


def mask_pii(data: Any, **_: Any) -> Any:
    """Passed to Langfuse(mask=...): called on every input/output/metadata before export."""
    if isinstance(data, str):
        return _PHONE.sub("[phone]", _EMAIL.sub("[email]", data))
    if isinstance(data, dict):
        return {k: mask_pii(v) for k, v in data.items()}
    if isinstance(data, list):
        return [mask_pii(v) for v in data]
    return data


class LangfuseSink:
    def __init__(self, client: Any | None = None, settings: Settings | None = None) -> None:
        s = settings or get_settings()
        self.client = client
        if self.client is None and s.langfuse_enabled and s.langfuse_public_key:
            from langfuse import Langfuse

            self.client = Langfuse(public_key=s.langfuse_public_key,
                                   secret_key=s.langfuse_secret_key.get_secret_value(),
                                   host=s.langfuse_host, mask=mask_pii)
            if not self.client.auth_check():
                log.warning("langfuse.auth_failed")  # keys wrong: stay quiet, never break the app
                self.client = None

    @property
    def enabled(self) -> bool:
        return self.client is not None

    async def __call__(self, e: Event) -> None:
        if self.client is None:
            return
        try:
            self._emit(e)
        except Exception:  # noqa: BLE001 - observability must never affect the conversation
            log.exception("langfuse.emit_failed", kind=e.kind)

    def _emit(self, e: Event) -> None:
        from langfuse import propagate_attributes

        c, p = self.client, e.payload
        assert c is not None
        ctx = {"trace_id": c.create_trace_id(seed=str(e.session_id))}
        with propagate_attributes(session_id=str(e.session_id)):
            if e.kind == "tool_call":
                obs = c.start_observation(
                    trace_context=ctx, name=str(p.get("name")), as_type="tool", input=p.get("args"),
                    output=p.get("result"), level="ERROR" if not p.get("ok") else "DEFAULT",
                    status_message=p.get("error"), metadata={"latency_ms": p.get("latency_ms"), "ui": p.get("ui")})
                ret = p.get("retrieval")
                if ret:  # what the RAG fetch retrieved and with which scores
                    c.start_observation(trace_context={"trace_id": ctx["trace_id"], "parent_span_id": obs.id},
                                        name="inventory_search", as_type="retriever",
                                        input={"query": ret.get("query"), "filters": ret.get("filters")},
                                        output=ret.get("top"),
                                        metadata={k: ret.get(k) for k in ("candidates", "confidence", "degraded",
                                                                          "relaxed", "embed_ms", "total_ms")}).end()
                obs.end()
            elif e.kind == "guard_event":
                c.start_observation(trace_context=ctx, name=str(p.get("kind")), as_type="guardrail",
                                    input=p.get("excerpt"), output=p.get("action"), level="WARNING",
                                    metadata={k: v for k, v in p.items() if k != "excerpt"}).end()
            elif e.kind in ("user_utterance", "assistant_utterance"):
                c.create_event(trace_context=ctx, name=e.kind, input=p.get("text") if e.kind[0] == "u" else None,
                               output=p.get("text") if e.kind[0] == "a" else None,
                               metadata={k: v for k, v in p.items() if k != "text"})
            elif e.kind in ("session_started", "session_ended", "config_drift", "provider_error", "lead_created"):
                c.create_event(trace_context=ctx, name=e.kind, metadata=p,
                               level="WARNING" if e.kind in ("config_drift", "provider_error") else "DEFAULT")

    def flush(self) -> None:
        if self.client is not None:
            self.client.flush()
