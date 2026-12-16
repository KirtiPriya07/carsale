from __future__ import annotations

from typing import Any

from app.realtime.text_agent import HISTORY_ITEMS, recent


def _turn(n: int, tools: int) -> list[dict[str, Any]]:
    calls = [x for i in range(tools) for x in ({"type": "function_call", "call_id": f"{n}-{i}"},
                                               {"type": "function_call_output", "call_id": f"{n}-{i}"})]
    return [{"role": "user", "content": str(n)}, *calls, {"role": "assistant", "content": "ok"}]


def test_trimmed_history_starts_at_a_buyer_message() -> None:
    history = [x for n in range(12) for x in _turn(n, 2)]
    kept = recent(history)
    assert kept[0]["role"] == "user" and len(kept) <= HISTORY_ITEMS and kept[-1] == history[-1]


def test_one_very_long_turn_is_kept_whole() -> None:
    history = [*_turn(0, 1), *_turn(1, 20)]
    assert recent(history) == _turn(1, 20)
