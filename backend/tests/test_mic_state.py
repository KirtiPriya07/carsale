"""Mic off means a text chat: the agent is told through the [screen] note and its replies are not spoken."""

from __future__ import annotations

from typing import cast

from app.protocol.ui import UIEvent
from tests.test_config_lock import FakeSideband, _runtime


def _ev(cseq: int, muted: bool) -> UIEvent:
    return UIEvent(cseq=cseq, type="mic_state", payload={"muted": muted})


async def test_mute_and_unmute_update_the_screen_note() -> None:
    rt, sb, _ = _runtime()
    assert "mic: live" in rt.screen_note()
    await rt.on_user_event(_ev(1, True))
    assert "mic: OFF" in rt.screen_note()
    notes = [e for e in cast(FakeSideband, sb).sent if e.get("type") == "conversation.item.create"]
    assert notes and "mic: OFF" in notes[-1]["item"]["content"][0]["text"]
    assert not any(e.get("type") == "response.create" for e in sb.sent)  # informs, never forces a reply
    await rt.on_user_event(_ev(2, False))
    assert "mic: live" in rt.screen_note()


async def test_replayed_mic_event_is_idempotent() -> None:
    rt, sb, _ = _runtime()
    await rt.on_user_event(_ev(1, True))
    sent = len(sb.sent)
    await rt.on_user_event(_ev(1, True))
    assert len(sb.sent) == sent


async def test_replies_are_text_while_the_mic_is_off_and_spoken_when_it_is_on() -> None:
    rt, sb, _ = _runtime()
    await rt.on_user_event(_ev(1, True))
    await rt.create_response("greet")
    assert sb.sent[-1] == {"type": "response.create",
                           "response": {"instructions": "greet", "output_modalities": ["text"]}}
    await rt.on_sideband_event({"type": "response.done", "response": {}})
    await rt.on_user_event(_ev(2, False))
    await rt.create_response()
    assert sb.sent[-1] == {"type": "response.create"}
