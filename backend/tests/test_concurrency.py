"""ADR-0034: one response in flight at a time, and the latest buyer intent wins."""

from __future__ import annotations

import asyncio
from typing import Any

from app.protocol.ui import FocusVehicle, OpenDetail, UIEvent
from app.realtime import responses
from app.realtime.runtime import SessionRuntime
from tests.test_config_lock import FakeSideband, _runtime


def _quiet_runtime() -> tuple[SessionRuntime, FakeSideband]:
    rt, sb, _ = _runtime()

    async def noop(*a: Any, **k: Any) -> None:
        return None

    rt.log = noop  # type: ignore[method-assign]
    return rt, sb


def _creates(sb: FakeSideband) -> list[dict[str, Any]]:
    return [e for e in sb.sent if e["type"] == "response.create"]


async def _provider(rt: SessionRuntime, kind: str, rid: str, status: str = "completed") -> None:
    await rt.on_sideband_event({"type": f"response.{kind}", "response": {"id": rid, "status": status}})


async def test_concurrent_requests_send_one_response_at_a_time() -> None:
    rt, sb = _quiet_runtime()
    both = [asyncio.create_task(rt.create_response("a")), asyncio.create_task(rt.create_response("b"))]
    await asyncio.sleep(0.01)
    assert len(_creates(sb)) == 1  # before any response.created has come back
    await _provider(rt, "created", "r1")
    await _provider(rt, "done", "r1")
    await asyncio.gather(*both)
    assert [e["response"]["instructions"] for e in _creates(sb)] == ["a", "b"]


async def test_a_collision_is_requeued_not_lost() -> None:
    rt, sb = _quiet_runtime()
    await rt.create_response("correct the price")
    await rt.on_sideband_event({"type": "error", "error": {"code": responses.COLLISION}})
    assert not rt.quiet()
    await _provider(rt, "done", "vad")
    assert [e["response"]["instructions"] for e in _creates(sb)] == ["correct the price"] * 2


async def test_a_plain_reply_is_dropped_once_the_buyer_has_moved_on() -> None:
    rt, sb = _quiet_runtime()
    await rt.create_response()
    await rt.on_sideband_event({"type": "error", "error": {"code": responses.COLLISION}})
    await rt.on_sideband_event({"type": "input_audio_buffer.speech_started"})
    await _provider(rt, "done", "vad")
    assert len(_creates(sb)) == 1


async def test_screen_change_from_a_talked_over_reply_is_only_offered() -> None:
    rt, _ = _quiet_runtime()
    await _provider(rt, "created", "r1")
    rt._call_response["c1"] = "r1"  # noqa: SLF001
    assert not rt._superseded("c1")  # noqa: SLF001
    await rt.on_sideband_event({"type": "input_audio_buffer.speech_started"})
    await _provider(rt, "done", "r1", "cancelled")
    assert rt._superseded("c1")  # noqa: SLF001
    assert await rt.emit_ui(OpenDetail(id="V001"), superseded=True) == "suggest"
    assert await rt.emit_ui(FocusVehicle(id="V001")) == "apply"


async def test_tools_run_one_at_a_time_in_call_order() -> None:
    rt, _ = _quiet_runtime()
    order: list[str] = []

    async def slow(call_id: str, name: str, args_json: str, started: float) -> dict[str, Any]:
        await asyncio.sleep(0.02 if call_id == "old" else 0)
        order.append(call_id)
        return {}

    rt._execute_tool = slow  # type: ignore[method-assign]
    await asyncio.gather(rt.execute_tool("old", "update_search", "{}"), rt.execute_tool("new", "update_search", "{}"))
    assert order == ["old", "new"]


async def test_greeting_waits_for_the_control_channel_and_the_config_is_reasserted() -> None:
    rt, sb = _quiet_runtime()
    rt.sb = None
    await rt.on_user_event(UIEvent(cseq=1, type="voice_ready"))
    assert sb.sent == []
    await rt.attach_sideband(sb)  # type: ignore[arg-type]
    kinds = [e["type"] for e in sb.sent]
    assert kinds[0] == "session.update" and kinds[-1] == "response.create"


async def test_only_known_latency_metrics_are_recorded() -> None:
    rt, _ = _quiet_runtime()
    logged: list[dict[str, Any]] = []

    async def log(kind: str, payload: dict[str, Any], *a: Any, **k: Any) -> None:
        logged.append(payload)

    rt.log = log  # type: ignore[method-assign]
    samples: list[dict[str, Any]] = [{"metric": "ttfa", "ms": 800}, {"metric": "x", "ms": 1},
                                     {"metric": "ttfa", "ms": -1}]
    for n, payload in enumerate(samples):
        await rt.on_user_event(UIEvent(cseq=n, type="latency", payload=payload))
    assert logged == [{"metric": "ttfa", "ms": 800}]
