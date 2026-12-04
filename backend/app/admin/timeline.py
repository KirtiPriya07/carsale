"""Turn the append-only event log into the admin transcript (ADR-0024). Pure functions: no DB, easy to test.

Each item has a `lane` (user | assistant | tool | ui | guard | system) so the template can render chat bubbles,
expandable tool cards (args, RAG candidates with scores, latency), UI actions and guard events inline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.realtime import transcript

LOW_CONFIDENCE = 0.5


@dataclass
class Item:
    lane: str
    kind: str
    ts: datetime | None
    title: str = ""
    text: str = ""
    badge: str = ""
    level: str = "secondary"  # bootstrap/tabler colour
    details: dict[str, Any] = field(default_factory=dict)


def _tool_item(ts: datetime | None, p: dict[str, Any]) -> Item:
    ret = p.get("retrieval") or {}
    details: dict[str, Any] = {"args": p.get("args"), "result": p.get("result"), "ui": p.get("ui") or []}
    if ret:
        details["retrieval"] = {
            "query": ret.get("query"), "filters": ret.get("filters"), "candidates": ret.get("candidates"),
            "confidence": ret.get("confidence"), "degraded": ret.get("degraded"), "relaxed": ret.get("relaxed"),
            "embed_ms": ret.get("embed_ms"), "total_ms": ret.get("total_ms"), "top": ret.get("top") or [],
        }
    ok = bool(p.get("ok"))
    return Item("tool", "tool_call", ts, title=str(p.get("name")), badge=f"{p.get('latency_ms', 0)} ms",
                level="success" if ok else "danger", text="" if ok else str(p.get("error") or "error"),
                details=details)


def build_timeline(events: list[tuple[str, dict[str, Any], datetime | None]]) -> list[Item]:
    """`events` in conversation order."""
    out: list[Item] = []
    cuts = {p.get("item_id"): int(p.get("heard_ms") or 0) for k, p, _ in events if k == "assistant_truncated"}
    for kind, p, ts in events:
        if kind == "user_utterance":
            details = {}
            if p.get("source") == "asr":
                confidence = p.get("confidence")
                details = {"note": "Separate speech-to-text of the audio the agent heard.", "confidence": confidence,
                           "unsure": confidence is not None and confidence < LOW_CONFIDENCE}
            out.append(Item("user", kind, ts, text=str(p.get("text", "")), badge=str(p.get("mode", "")),
                            details=details))
        elif kind == "assistant_utterance":
            line = transcript.lines([(kind, p, 0)] + ([(
                "assistant_truncated", {"item_id": p["item_id"], "heard_ms": cuts[p["item_id"]]}, 0)]
                if p.get("item_id") in cuts else []))[0]
            out.append(Item("assistant", kind, ts, text=line.text,
                            badge="interrupted" if line.interrupted else "", level="warning",
                            details={"unheard": line.unheard} if line.unheard else {}))
        elif kind == "tool_call":
            out.append(_tool_item(ts, p))
        elif kind == "ui_action":
            out.append(Item("ui", kind, ts, title=str(p.get("type")), text=str(p.get("caption") or ""),
                            badge=str(p.get("mode", "")), level="info" if p.get("mode") == "apply" else "warning"))
        elif kind == "user_ui_event":
            out.append(Item("ui", kind, ts, title=f"user: {p.get('type')}", text=str(p.get("payload") or ""),
                            level="primary"))
        elif kind == "profile_update":
            out.append(Item("system", kind, ts, title="buyer profile",
                            text=f"{p.get('field')}: {p.get('old')} → {p.get('new')}", level="teal"))
        elif kind == "guard_event":
            out.append(Item("guard", kind, ts, title=str(p.get("kind")), badge=str(p.get("action")),
                            text=str(p.get("excerpt") or p.get("amounts") or ""), level="danger",
                            details={k: v for k, v in p.items() if k != "excerpt"}))
        elif kind in ("config_drift", "provider_error", "ai_drop"):
            out.append(Item("guard", kind, ts, title=kind.replace("_", " "), level="danger",
                            text=str(p.get("fields") or p.get("message") or p.get("reason") or "")))
        elif kind == "handoff":
            out.append(Item("system", kind, ts, title="session profile", text=str(p.get("profile", "")), level="teal"))
        elif kind == "lead_created":  # contact details are in the lead record, never in the event log
            out.append(Item("system", kind, ts, title="📞 callback requested",
                            text=f"{p.get('kind')} {p.get('vehicle_id') or ''}".strip(), level="warning"))
        elif kind in ("session_started", "session_resumed", "session_ended", "vehicle_selected",
                      "handoff_requested",
                      "demand_gap"):
            out.append(Item("system", kind, ts, title=kind.replace("_", " "),
                            text=", ".join(f"{k}={v}" for k, v in p.items() if v not in (None, "", {}, [])),
                            level="secondary"))
        # speech_started, ui_ack, etc. are noise in a transcript: kept in the raw event log view only
    return out


def summarise(items: list[Item]) -> dict[str, int]:
    return {
        "turns": sum(1 for i in items if i.lane == "user"),
        "tool_calls": sum(1 for i in items if i.kind == "tool_call"),
        "tool_errors": sum(1 for i in items if i.kind == "tool_call" and i.level == "danger"),
        "guard_events": sum(1 for i in items if i.lane == "guard"),
        "interruptions": sum(1 for i in items if i.badge == "interrupted"),
    }
