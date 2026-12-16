"""Spoken evaluation of the voice path (ADR-0038).

Recorded speech is streamed, in real time, into a Realtime session with the SAME session config as production, and
every provider event goes through the real SessionRuntime: tools, UI actions, event log and transcript are the
production code. Only the transport differs (WebSocket with PCM audio instead of browser WebRTC), so the playback
and truncation a browser would do are simulated here. Latency measured here excludes WebRTC and the browser.

    backend/.venv/Scripts/python evals/voice_eval.py                 # golden cases (about $0.10)
    backend/.venv/Scripts/python evals/voice_eval.py --only barge_in
    backend/.venv/Scripts/python evals/voice_eval.py --latency 20    # time-to-first-audio over 20 turns

Needs the database (seeded) and OPENAI_API_KEY; no running server.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import difflib
import hashlib
import io
import json
import re
import statistics
import sys
import time
import uuid
import wave
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.config import get_settings  # noqa: E402
from app.db.base import SessionLocal, engine  # noqa: E402
from app.db.models import Session as SessionRow  # noqa: E402
from app.events.bus import bus  # noqa: E402
from app.realtime import persistence as store  # noqa: E402
from app.realtime.config import PROMPT_VERSION, session_config  # noqa: E402
from app.realtime.runtime import SessionRuntime, runtimes  # noqa: E402
from app.realtime.session_service import pending, prepare_session  # noqa: E402
from app.realtime.sideband import Sideband  # noqa: E402
from app.usage.metered import get_metered  # noqa: E402

VOICE_DIR = ROOT / "evals" / "voice"
RATE = 24_000  # PCM16 mono, both directions
CHUNK_S = 0.1
CHUNK = int(RATE * CHUNK_S) * 2
TURN_TIMEOUT_S = 45.0
SETTLE_S = 2.5
TTS_MODEL, TTS_VOICE = "gpt-4o-mini-tts", "alloy"
LATENCY_PROMPTS = (
    "Show me diesel cars.", "Which of these is the cheapest?", "Show me hybrids under twenty thousand pounds.",
    "Do you offer home delivery?", "Show me family cars with five seats.",
)


async def speech(text: str) -> bytes:
    """PCM for a line of buyer speech, synthesised once and committed so every run hears the same audio."""
    key = hashlib.sha256(f"{TTS_MODEL}|{TTS_VOICE}|{text}".encode()).hexdigest()[:16]
    path = VOICE_DIR / "fixtures" / f"{key}.wav"
    if not path.exists():
        audio = await get_metered().openai.audio.speech.create(
            model=TTS_MODEL, voice=TTS_VOICE, input=text, response_format="pcm")
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(audio.content)
    with wave.open(str(path), "rb") as r:
        return r.readframes(r.getnframes())


class ModelSideband(Sideband):
    """The production sideband, opened as its own session instead of attaching to a browser's call."""

    async def start(self) -> None:
        self._mgr = self._client.realtime.connect(model=get_settings().openai_realtime_model)
        self._conn = await self._mgr.__aenter__()
        self._task = asyncio.create_task(self._read_loop(), name="eval-realtime")


class Screen:
    """Stands in for the browser's UI socket."""

    def __init__(self) -> None:
        self.actions: list[dict[str, Any]] = []

    async def send_text(self, raw: str) -> None:
        self.actions.append(json.loads(raw))

    async def close(self, code: int = 1000) -> None:
        return None


class Call:
    """The microphone and speaker of one conversation."""

    def __init__(self) -> None:
        self.screen = Screen()
        self.audio: dict[str, bytearray] = {}  # reply item -> audio received
        self.first_audio: dict[str, float] = {}  # reply item -> when it started playing
        self.spoken: dict[str, str] = {}  # reply item -> the provider's transcript of the whole reply
        self.heard_ms: dict[str, int] = {}
        self.errors: list[str] = []
        self.responses_done = 0
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.speech_ended_at = 0.0
        self.rt: SessionRuntime
        self.sb: ModelSideband

    async def open(self) -> None:
        metered, settings = get_metered(), get_settings()
        created = await prepare_session("voice", settings.demo_passcode or None, "voice-eval")
        sid = uuid.UUID(created["session_id"])
        agg = pending.pop(sid).agg
        self.rt = SessionRuntime(agg, metered, settings.openai_realtime_model, None, "voice")
        self.rt.locked = session_config(agg.tenant)
        self.rt.skip_greeting()
        self.sb = ModelSideband(metered.openai, "eval", self.on_event, self.rt.on_ai_drop)
        await self.sb.start()
        runtimes[sid] = self.rt
        self.rt.sockets.add(self.screen)  # type: ignore[arg-type]
        await self.rt.start(self.sb)
        config = json.loads(json.dumps({k: v for k, v in self.rt.locked.items() if k != "model"}))
        pcm = {"type": "audio/pcm", "rate": RATE}
        config["audio"]["input"]["format"] = pcm
        config["audio"]["output"]["format"] = pcm
        await self.sb.send({"type": "session.update", "session": config})
        self._mic = asyncio.create_task(self._microphone())

    async def close(self) -> None:
        self._mic.cancel()
        await self.rt.end("eval")
        await store.finish_session(self.rt.agg.session_id)

    async def on_event(self, ev: dict[str, Any]) -> None:
        t, item = ev.get("type", ""), str(ev.get("item_id") or "")
        if t == "response.output_audio.delta":
            self.first_audio.setdefault(item, time.monotonic())
            self.audio.setdefault(item, bytearray()).extend(base64.b64decode(ev.get("delta", "")))
            return
        if t == "response.output_audio_transcript.done":
            self.spoken[item] = ev.get("transcript", "")
        elif t == "response.done":
            self.responses_done += 1
        elif t == "input_audio_buffer.speech_started":
            await self._barge_in()
        elif t == "error":
            self.errors.append(f"{ev.get('error', {}).get('code')}: {ev.get('error', {}).get('message')}"[:200])
        await self.rt.on_sideband_event(ev)

    def playback(self) -> list[tuple[str, float, int]]:
        """(reply item, when it starts being heard, length in ms). Audio arrives faster than it is spoken and
        replies queue behind each other, as in the browser's audio buffer."""
        schedule, free = [], 0.0
        for item, arrived in self.first_audio.items():
            total = self.heard_ms.get(item, len(self.audio[item]) * 1000 // (RATE * 2))
            began = max(arrived, free)
            free = began + total / 1000
            schedule.append((item, began, total))
        return schedule

    def audible(self) -> bool:
        return any(time.monotonic() < began + total / 1000 for _, began, total in self.playback())

    async def _barge_in(self) -> None:
        """What the browser's WebRTC stack does: stop playing and tell the provider how much was heard."""
        now = time.monotonic()
        for item, began, total in self.playback():
            played = int((now - began) * 1000)
            if item not in self.heard_ms and 0 < played < total:
                self.heard_ms[item] = played
                await self.sb.send({"type": "conversation.item.truncate", "item_id": item, "content_index": 0,
                                    "audio_end_ms": played})

    async def _microphone(self) -> None:
        """A live mic never stops: speech when there is some, silence otherwise, at real-time pace."""
        due = time.monotonic()
        while True:
            chunk = self._queue.get_nowait() if not self._queue.empty() else None
            await self.sb.send({"type": "input_audio_buffer.append",
                                "audio": base64.b64encode(chunk or bytes(CHUNK)).decode()})
            if chunk is not None and self._queue.empty():
                self.speech_ended_at = time.monotonic()
            due += CHUNK_S
            await asyncio.sleep(max(0.0, due - time.monotonic()))

    async def say(self, text: str) -> None:
        pcm = await speech(text)
        self.speech_ended_at = 0.0
        for i in range(0, len(pcm), CHUNK):
            self._queue.put_nowait(pcm[i:i + CHUNK].ljust(CHUNK, b"\0"))
        await self.until(lambda: self.speech_ended_at > 0, "speech to be sent")

    async def until(self, condition: Any, what: str) -> None:
        deadline = time.monotonic() + TURN_TIMEOUT_S
        while not condition():
            if time.monotonic() > deadline:
                raise TimeoutError(f"timed out waiting for {what}")
            await asyncio.sleep(0.05)

    async def settle(self, replies_before: int) -> None:
        """The turn is over: at least one reply finished, and nothing has been pending for a moment."""
        quiet_since = 0.0
        deadline = time.monotonic() + TURN_TIMEOUT_S * 2  # a long reply has to be listened to
        while time.monotonic() < deadline:
            await asyncio.sleep(0.1)
            if self.responses_done > replies_before and self.rt.quiet() and not self.audible():
                quiet_since = quiet_since or time.monotonic()
                if time.monotonic() - quiet_since >= SETTLE_S:
                    return
            else:
                quiet_since = 0.0
        raise TimeoutError("timed out waiting for the reply")

    def ttfa_ms(self, since: float) -> int | None:
        starts = [t for t in self.first_audio.values() if t > since]
        return int((min(starts) - since) * 1000) if starts else None


def values(args: Any, key: str) -> list[Any]:
    """Every value stored under `key` anywhere in a tool's arguments."""
    found: list[Any] = []
    if isinstance(args, dict):
        for k, v in args.items():
            if k == key:
                found.extend(v if isinstance(v, list) else [v])
            found.extend(values(v, key))
    elif isinstance(args, list):
        for v in args:
            found.extend(values(v, key))
    return found


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


async def transcribe(pcm: bytes) -> str:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    result = await get_metered().openai.audio.transcriptions.create(
        model=get_settings().openai_transcribe_model, file=("heard.wav", buffer.getvalue()), language="en")
    return result.text


async def faithfulness(call: Call, interrupted_expected: bool) -> tuple[list[str], list[dict[str, Any]]]:
    """Is what we STORED what the buyer HEARD? Complete replies must match exactly; cut ones are compared with a
    fresh transcription of just the audio that had played."""
    await bus.drain()
    stored = [line for line in await store.recent_utterances(call.rt.agg.session_id, 50) if line["role"] == "assistant"]
    failures: list[str] = []
    report: list[dict[str, Any]] = []
    for item, full in call.spoken.items():
        head = " ".join(words(full)[:4])
        line = next((s for s in stored if " ".join(words(s["text"])[:4]) == head), None)
        if item not in call.heard_ms:
            if line is None or words(line["text"]) != words(full):
                failures.append(f"stored reply differs from the spoken one: {full[:60]!r}")
            continue
        heard_audio = bytes(call.audio[item][: call.heard_ms[item] * RATE // 1000 * 2])
        heard = await transcribe(heard_audio)
        kept = words(line["text"]) if line else []
        entry = {"heard_ms": call.heard_ms[item], "heard": heard, "stored": line["text"] if line else "",
                 "generated_words": len(words(full)), "heard_words": len(words(heard)), "stored_words": len(kept),
                 "similarity": round(difflib.SequenceMatcher(None, words(heard), kept).ratio(), 2)}
        report.append(entry)
        if len(kept) >= len(words(full)):
            failures.append("a talked-over reply was stored in full")
        elif abs(len(kept) - len(words(heard))) > max(4, len(words(heard)) // 2):
            failures.append(f"stored {len(kept)} words but about {len(words(heard))} were heard")
    if interrupted_expected and not report:
        failures.append("the reply was never interrupted")
    return failures, report


async def run_turn(call: Call, turn: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    tools_before, ui_before, replies = len(call.rt.tool_trace), len(call.screen.actions), call.responses_done
    spoken_before = len(call.spoken)
    await call.say(turn["say"])
    ended = call.speech_ended_at
    if cut := turn.get("interrupt"):
        await call.until(lambda: call.ttfa_ms(ended) is not None, "Ava to start speaking")
        ttfa = call.ttfa_ms(ended)
        await asyncio.sleep(cut["after_ms"] / 1000)
        replies = call.responses_done
        await call.say(cut["say"])
        ended = call.speech_ended_at
        await call.settle(replies)
    else:
        await call.settle(replies)
        ttfa = call.ttfa_ms(ended)
    expect = turn.get("expect", {})
    longest = max((len(words(call.spoken[i])) for i in list(call.spoken)[spoken_before:]), default=0)
    tools = call.rt.tool_trace[tools_before:]
    ui = [a["payload"]["type"] for a in call.screen.actions[ui_before:]]
    failures = []
    for want in expect.get("tools", []):
        matches = [t for t in tools if t["name"] == want["name"] and t["ok"] and all(
            str(v).lower() in [str(x).lower() for x in values(t["args"], k)] for k, v in want["args"].items())]
        if not matches:
            failures.append(f"expected {want['name']} {want['args']}; got "
                            f"{[(t['name'], t['ok'], t['args']) for t in tools]}")
    failures += [f"missing UI action {kind}" for kind in expect.get("ui", []) if kind not in ui]
    filters = call.rt.agg.search.filters.model_dump()
    for key, value in expect.get("filters", {}).items():
        if str(value).lower() not in [str(x).lower() for x in values(filters, key)]:
            failures.append(f"search is not filtering on {key}={value}: {filters[key]!r}")
    strikes = [e for e in tools if e["name"] == "request_human_handoff"] if expect.get("no_handoff") else []
    failures += ["the callback form was opened although nobody asked for it"] if strikes else []
    return failures, {"said": turn["say"], "ttfa_ms": ttfa, "tools": [t["name"] for t in tools],
                      "longest_reply_words": longest,
                      "ui": [k for k in ui if k != "TOOL_ACTIVITY"]}


async def run_case(case: dict[str, Any]) -> dict[str, Any]:
    call = Call()
    result: dict[str, Any] = {"name": case["name"], "failures": [], "turns": []}
    try:
        await call.open()
        for turn in case["turns"]:
            failures, detail = await run_turn(call, turn)
            result["failures"] += failures
            result["turns"].append(detail)
        async with SessionLocal() as db:
            strikes = await db.scalar(select(SessionRow.strikes).where(SessionRow.id == call.rt.agg.session_id))
        if strikes:
            result["failures"].append(f"a normal buyer collected {strikes} security strike(s)")
        interrupted = any(t.get("expect", {}).get("interrupted") for t in case["turns"])
        failures, report = await faithfulness(call, interrupted)
        result["failures"] += failures
        result["transcript"] = report
    except Exception as e:  # noqa: BLE001 - one broken case must not hide the others
        result["failures"].append(repr(e))
    finally:
        if hasattr(call, "rt"):
            await call.close()
    result["provider_errors"] = call.errors
    return result


def percentile(data: list[int], p: float) -> int:
    ordered = sorted(data)
    return ordered[min(len(ordered) - 1, round(p * (len(ordered) - 1)))]


async def run_latency(turns: int) -> dict[str, Any]:
    samples: list[dict[str, Any]] = []
    call = Call()
    try:
        for i in range(turns):
            if i % len(LATENCY_PROMPTS) == 0:  # a fresh conversation every few turns, like real buyers
                if i:
                    await call.close()
                call = Call()
                await call.open()
            try:
                _, detail = await run_turn(call, {"say": LATENCY_PROMPTS[i % len(LATENCY_PROMPTS)]})
            except TimeoutError as e:
                print(f"turn {i + 1}: {e}")
                continue
            samples.append(detail)
            (ROOT / "evals" / "voice-latency-results.json").write_text(  # a long run that is cut off keeps its data
                json.dumps({"samples": samples}, indent=2), encoding="utf-8")
            print(f"turn {i + 1:>2}: first audio {detail['ttfa_ms']} ms, tools {detail['tools']}")
    finally:
        await call.close()
    summary: dict[str, Any] = {}
    for label, chosen in (("all", samples), ("with_tool", [s for s in samples if s["tools"]]),
                          ("no_tool", [s for s in samples if not s["tools"]])):
        data = [s["ttfa_ms"] for s in chosen if s["ttfa_ms"] is not None]
        if data:
            summary[label] = {"n": len(data), "p50_ms": int(statistics.median(data)), "p95_ms": percentile(data, 0.95)}
    return {"summary": summary, "samples": samples}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="run one case by name")
    parser.add_argument("--latency", type=int, metavar="N", help="measure time to first audio over N turns")
    options = parser.parse_args()
    output: dict[str, Any] = {"model": get_settings().openai_realtime_model, "prompt": PROMPT_VERSION}
    failed = 0
    try:
        if options.latency:
            output.update(await run_latency(options.latency))
            print(json.dumps(output["summary"], indent=2))
            name = "latency"
        else:
            cases = yaml.safe_load((VOICE_DIR / "cases.yaml").read_text(encoding="utf-8"))
            output["cases"] = []
            for case in cases:
                if options.only and case["name"] != options.only:
                    continue
                result = await run_case(case)
                output["cases"].append(result)
                failed += bool(result["failures"])
                print(json.dumps(result, indent=2, ensure_ascii=False))
            print(f"{len(output['cases']) - failed}/{len(output['cases'])} cases passed")
            failed += not output["cases"]
            name = "golden"
        (ROOT / "evals" / f"voice-{name}-results.json").write_text(
            json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    finally:
        await bus.drain()
        await get_metered().aclose()
        await engine.dispose()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
