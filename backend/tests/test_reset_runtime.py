"""SessionRuntime enforces a spoken reset on the model's tool calls (seeded DB)."""

from __future__ import annotations

from typing import Any

from app.realtime import runtime as rt_module
from app.tools.base import ToolOutcome
from tests.test_config_lock import _runtime


def _spy(monkeypatch: Any) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    async def run(name: str, args: str, ctx: Any) -> ToolOutcome:
        calls.append((name, args))
        return ToolOutcome(name, True, {}, None, None, 0, {})

    async def save(*a: Any) -> None:
        return None

    monkeypatch.setattr(rt_module.registry, "run", run)
    monkeypatch.setattr(rt_module.store, "save_aggregate", save)
    return calls


async def test_the_models_search_is_made_a_clean_one(monkeypatch: Any) -> None:
    calls = _spy(monkeypatch)
    rt, _, _ = _runtime()
    rt._note_intents("remove all the filters, just red cars")
    await rt.execute_tool("c1", "update_search", '{"set": {"colours": ["red"]}}')
    await rt.execute_tool("c2", "update_search", '{"set": {"fuel": ["petrol"]}}')
    assert '"clear_all": true' in calls[0][1] and "clear_all" not in calls[1][1]  # once only


async def test_a_profile_update_lands_on_a_cleared_search(monkeypatch: Any) -> None:
    calls = _spy(monkeypatch)
    rt, _, _ = _runtime()
    rt._note_intents("reset everything, I love blue")
    await rt.execute_tool("c1", "update_buyer_profile", '{"colours_preferred": ["blue"]}')
    assert [c[0] for c in calls] == ["update_search", "update_buyer_profile"]


async def test_a_reset_only_talked_about_is_carried_out(monkeypatch: Any) -> None:
    calls = _spy(monkeypatch)
    rt, _, _ = _runtime()
    rt._note_intents("reset everything")
    await rt.ensure_reset()
    await rt.ensure_reset()
    assert calls == [("update_search", '{"clear_all": true}')]
