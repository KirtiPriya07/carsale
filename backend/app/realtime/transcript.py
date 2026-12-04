"""An honest transcript (ADR-0035). Pure functions over the append-only event log.

- Order is the conversation's order (`position`: when the item entered the conversation), not the order in which
  rows were written: the buyer's transcription usually completes after the reply to it has started.
- A reply the buyer talked over is shown only as far as it was heard. The cut is an ESTIMATE: the provider reports
  how many milliseconds were played, not which words, so the text is cut in proportion.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

SPEECH_CHARS_PER_S = 15  # used when the reply's audio length is unknown (cut off before it finished generating)
AUDIO_MS_PER_TOKEN = 50  # Realtime assistant audio: one output token per 50 ms
CUT = "…"


def heard_estimate(text: str, heard_ms: int, audio_ms: int | None = None) -> str:
    total = audio_ms or len(text) * 1000 / SPEECH_CHARS_PER_S
    if not text or heard_ms >= total:
        return text
    head = text[: int(len(text) * max(heard_ms, 0) / total)]
    return head[: head.rfind(" ")].rstrip() if " " in head else ""


@dataclass
class Line:
    role: str  # user | assistant
    text: str  # what was said / heard
    unheard: str = ""  # generated but (approximately) never played
    interrupted: bool = False
    item_id: str = ""

    def as_caption(self) -> dict[str, str]:
        out = {"role": self.role, "text": f"{self.text} {CUT}".strip() if self.interrupted else self.text}
        if self.unheard:
            out["unheard"] = self.unheard
        return out


Row = tuple[str, Mapping[str, Any], int]  # kind, payload, position


def lines(rows: Iterable[Row]) -> list[Line]:
    """`rows` in insertion order; `assistant_truncated` rows correct the reply they name."""
    rows = list(rows)
    cuts = {str(p.get("item_id")): int(p.get("heard_ms") or 0) for k, p, _ in rows if k == "assistant_truncated"}
    out: list[Line] = []
    for kind, p, _ in sorted((r for r in rows if r[0] in ("user_utterance", "assistant_utterance")),
                             key=lambda r: r[2]):
        role = "user" if kind == "user_utterance" else "assistant"
        item_id, text = str(p.get("item_id") or ""), str(p.get("text", ""))
        line = Line(role, text, interrupted=bool(p.get("interrupted")), item_id=item_id)
        if role == "assistant" and item_id and item_id in cuts:
            heard = heard_estimate(text, cuts[item_id], p.get("audio_ms"))
            if heard != text:
                line.text, line.unheard, line.interrupted = heard, text[len(heard):].strip(), True
        out.append(line)
    return out
