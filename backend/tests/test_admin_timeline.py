from datetime import UTC, datetime

from app.admin.timeline import build_timeline, summarise

T = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def test_transcript_interleaves_bubbles_tools_and_guard() -> None:
    events = [
        ("session_started", {"mode": "voice"}, T),
        ("assistant_utterance", {"text": "Hi, I'm Ava", "interrupted": False}, T),
        ("user_utterance", {"text": "SUV under 25 grand", "mode": "voice"}, T),
        ("tool_call", {"name": "update_search", "ok": True, "latency_ms": 28, "args": {"set": {"price_max": 25000}},
                       "retrieval": {"query": "dog", "candidates": 43, "confidence": "high",
                                     "top": [{"id": "V158", "score": 0.7, "sim": 0.7}]}}, T),
        ("ui_action", {"type": "SET_RESULTS", "mode": "apply", "caption": "✦ 43 cars"}, T),
        ("assistant_utterance", {"text": "Found some", "interrupted": True}, T),
        ("guard_event", {"kind": "off_topic", "action": "log", "strike": 1, "excerpt": "leetcode"}, T),
        ("speech_started", {}, T),  # noise: must be dropped
        ("ui_ack", {"seq": 1}, T),  # noise
    ]
    items = build_timeline(events)
    assert [i.lane for i in items] == ["system", "assistant", "user", "tool", "ui", "assistant", "guard"]
    tool = items[3]
    assert tool.title == "update_search" and tool.badge == "28 ms" and tool.level == "success"
    assert tool.details["retrieval"]["top"][0]["id"] == "V158"  # RAG candidates + scores visible to admin
    s = summarise(items)
    assert s == {"turns": 1, "tool_calls": 1, "tool_errors": 0, "guard_events": 1, "interruptions": 1}


def test_failed_tool_is_marked() -> None:
    items = build_timeline([("tool_call", {"name": "get_vehicle_details", "ok": False, "error": "Unknown id V999",
                                           "latency_ms": 1, "args": {"id": "V999"}}, T)])
    assert items[0].level == "danger" and "V999" in items[0].text
    assert summarise(items)["tool_errors"] == 1
