"""Langfuse sink: event -> observation mapping, PII masking, and the no-op/failure-isolation guarantees."""

from __future__ import annotations

import uuid
from typing import Any

from app.events.bus import Event
from app.observability.langfuse_sink import LangfuseSink, mask_pii


class FakeObs:
    id = "obs1"

    def __init__(self, log: list[tuple[str, dict[str, Any]]], kw: dict[str, Any]) -> None:
        self.log, self.kw = log, kw

    def end(self) -> None:
        self.log.append(("end", self.kw))


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def create_trace_id(self, seed: str | None = None) -> str:
        return f"trace-{seed}"

    def start_observation(self, **kw: Any) -> FakeObs:
        self.calls.append(("observation", kw))
        return FakeObs(self.calls, kw)

    def create_event(self, **kw: Any) -> None:
        self.calls.append(("event", kw))


def _e(kind: str, payload: dict[str, Any]) -> Event:
    return Event(session_id=uuid.uuid4(), kind=kind, payload=payload, key=uuid.uuid4().hex)


async def test_tool_call_becomes_tool_plus_retriever() -> None:
    c = FakeClient()
    sink = LangfuseSink(client=c)
    await sink(_e("tool_call", {"name": "update_search", "ok": True, "latency_ms": 28, "args": {"set": {}},
                                "result": {"total": 43},
                                "retrieval": {"query": "dog", "filters": {}, "top": [{"id": "V1", "score": 0.7}],
                                              "candidates": 43}}))
    kinds = [kw["as_type"] for name, kw in c.calls if name == "observation"]
    assert kinds == ["tool", "retriever"]


async def test_guard_and_utterances_are_mapped() -> None:
    c = FakeClient()
    sink = LangfuseSink(client=c)
    await sink(_e("guard_event", {"kind": "injection", "action": "redirect", "excerpt": "ignore rules"}))
    await sink(_e("user_utterance", {"text": "hello"}))
    assert c.calls[0][1]["as_type"] == "guardrail"
    assert [name for name, _ in c.calls].count("event") == 1


async def test_disabled_sink_is_a_noop_and_failures_are_swallowed() -> None:
    off = LangfuseSink(client=None)
    assert not off.enabled
    await off(_e("tool_call", {"name": "x"}))  # no client: nothing happens

    class Boom(FakeClient):
        def start_observation(self, **kw: Any) -> FakeObs:
            raise RuntimeError("langfuse down")

    await LangfuseSink(client=Boom())(_e("tool_call", {"name": "x", "ok": True}))  # must not raise


def test_pii_is_masked_before_export() -> None:
    out = mask_pii({"text": "call me on 07700 900123 or sam@example.com", "n": 5})
    assert "07700" not in out["text"] and "sam@example.com" not in out["text"]
    assert out["n"] == 5
