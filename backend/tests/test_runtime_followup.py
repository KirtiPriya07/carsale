"""One reply per model response, however many tools it called (the cause of repeated answers in real sessions)."""

from __future__ import annotations

import asyncio
from typing import Any

from app.protocol.ui import UIHeartbeat
from app.realtime.runtime import SessionRuntime
from tests.test_config_lock import FakeSideband, _runtime


def _stubbed() -> tuple[SessionRuntime, FakeSideband, list[str]]:
    rt, sb, _ = _runtime()
    ran: list[str] = []

    async def execute_tool(call_id: str, name: str, args_json: str, started: float | None = None) -> dict[str, Any]:
        await asyncio.sleep(0.01 if name == "update_search" else 0)
        ran.append(call_id)
        return {"ok": True}

    async def noop(*a: Any, **k: Any) -> None:
        return None

    rt.execute_tool = execute_tool  # type: ignore[method-assign]
    rt.log = noop  # type: ignore[method-assign]
    return rt, sb, ran


async def _turn(rt: SessionRuntime, calls: list[tuple[str, str]], status: str = "completed") -> None:
    await rt.on_sideband_event({"type": "response.created"})
    for call_id, name in calls:
        await rt.on_sideband_event({"type": "response.function_call_arguments.done", "response_id": "r1",
                                    "call_id": call_id, "name": name, "arguments": "{}"})
    await rt.on_sideband_event({"type": "response.done", "response": {"id": "r1", "status": status, "output": [
        {"type": "function_call"} for _ in calls]}})
    while rt._tasks:  # noqa: SLF001
        await asyncio.gather(*list(rt._tasks))  # noqa: SLF001
        await asyncio.sleep(0)


def _count(sb: FakeSideband, kind: str) -> int:
    return sum(1 for e in sb.sent if e["type"] == kind
               and (kind != "conversation.item.create" or e["item"]["type"] == "function_call_output"))


async def test_two_tools_in_one_response_get_one_reply_after_both_outputs() -> None:
    rt, sb, ran = _stubbed()
    await _turn(rt, [("c1", "update_buyer_profile"), ("c2", "update_search")])
    assert sorted(ran) == ["c1", "c2"]
    assert _count(sb, "conversation.item.create") == 2
    assert _count(sb, "response.create") == 1
    assert sb.sent[-1]["type"] == "response.create"
    assert not rt.quiet()  # the reply we just asked for counts as in flight
    await rt.on_sideband_event({"type": "response.created"})
    await rt.on_sideband_event({"type": "response.done", "response": {"id": "r2", "status": "completed"}})
    assert rt.quiet()


async def test_interrupted_response_records_outputs_but_does_not_reply() -> None:
    rt, sb, _ = _stubbed()
    await _turn(rt, [("c1", "update_search")], status="cancelled")
    assert _count(sb, "conversation.item.create") == 1
    assert _count(sb, "response.create") == 0


async def test_redelivered_tool_call_runs_once() -> None:
    rt, sb, ran = _stubbed()
    await _turn(rt, [("c1", "update_search"), ("c1", "update_search")])
    assert ran == ["c1"] and _count(sb, "response.create") == 1


async def test_heartbeat_is_not_activity() -> None:
    rt, _, _ = _stubbed()
    rt.last_activity = 0.0

    async def touch(*a: Any) -> None:
        return None

    from app.realtime import persistence

    original, persistence.touch_lease = persistence.touch_lease, touch
    try:
        await rt.on_ui_message(None, UIHeartbeat().model_dump_json())  # type: ignore[arg-type]
    finally:
        persistence.touch_lease = original
    assert rt.last_activity == 0.0
