"""MeteredClient: the ONLY way the app calls an LLM / embedding / moderation / realtime API (CLAUDE.md rule 6).

Built on the OFFICIAL SDKs (openai, mistralai) - no hand-rolled HTTP (user rule: use existing libraries).
Every call: timeout, usage -> ledger (idempotent), structured log. Failures return None / raise ProviderError
so callers can degrade (e.g. search falls back to filter-only when embeddings fail).
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from typing import Any

import httpx2
import openai
import structlog
from cachetools import LRUCache
from mistralai.client import Mistral

from app.core.config import get_settings
from app.usage.ledger import Usage, new_id, record

log = structlog.get_logger()
KEEPALIVE_S = 120.0
WARM_EVERY_S = 60.0


class ProviderError(Exception):
    def __init__(self, provider: str, message: str, retryable: bool) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.retryable = retryable


class MeteredClient:
    def __init__(self) -> None:
        s = get_settings()
        self.s = s
        # keep provider connections open between buyers: the SDK's HTTP client drops an idle one after 5s by default
        pool = openai.DefaultAsyncHttpxClient(limits=httpx2.Limits(
            max_connections=100, max_keepalive_connections=20, keepalive_expiry=KEEPALIVE_S))
        self.openai = openai.AsyncOpenAI(api_key=s.openai_api_key.get_secret_value(), timeout=20.0, max_retries=1,
                                         http_client=pool)
        self._warmed = 0.0
        self.mistral = Mistral(api_key=s.mistral_api_key.get_secret_value())
        self._embed_cache: LRUCache[str, list[float]] = LRUCache(maxsize=2048)

    async def aclose(self) -> None:
        await self.openai.close()

    async def warm_up(self) -> None:
        """A buyer is about to talk: open the TLS connection now. A model lookup costs nothing."""
        if time.monotonic() - self._warmed < WARM_EVERY_S:
            return
        self._warmed = time.monotonic()
        try:
            await self.openai.models.retrieve(self.s.openai_realtime_model, timeout=5.0)
        except Exception as e:  # noqa: BLE001 - only an optimisation
            log.info("warm.failed", error=type(e).__name__)

    # ------------------------------------------------------------------ embeddings
    async def embed_query(self, text: str, session_id: uuid.UUID | None = None,
                          timeout_s: float = 1.5) -> list[float] | None:
        """Query embedding with LRU cache. Returns None on failure/timeout -> caller degrades to filters only."""
        key = hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()
        if (hit := self._embed_cache.get(key)) is not None:
            return hit
        t0 = time.perf_counter()
        try:
            r = await self.mistral.embeddings.create_async(
                model=self.s.mistral_embed_model, inputs=[text], timeout_ms=int(timeout_s * 1000))
        except Exception as e:  # noqa: BLE001 - SDK raises several types; all mean "degrade to filters"
            log.warning("embed.failed", error=repr(e)[:200], ms=round((time.perf_counter() - t0) * 1000))
            return None
        vec: list[float] = list(r.data[0].embedding or [])
        self._embed_cache[key] = vec
        await record(Usage(provider="mistral", model=self.s.mistral_embed_model, purpose="embed",
                           response_id=new_id("embed"), session_id=session_id,
                           input_text=r.usage.prompt_tokens or 0))
        log.info("embed.ok", ms=round((time.perf_counter() - t0) * 1000))
        return vec

    # ------------------------------------------------------------------ Mistral chat (JSON)
    async def mistral_json(self, messages: list[dict[str, str]], purpose: str,
                           session_id: uuid.UUID | None = None, temperature: float = 0.2,
                           timeout_s: float = 8.0) -> dict[str, Any]:
        try:
            r = await self.mistral.chat.complete_async(
                model=self.s.mistral_chat_model, messages=messages, temperature=temperature,  # type: ignore[arg-type]
                response_format={"type": "json_object"}, timeout_ms=int(timeout_s * 1000))
        except Exception as e:  # noqa: BLE001
            raise ProviderError("mistral", repr(e)[:200], retryable=True) from e
        u = r.usage
        await record(Usage(provider="mistral", model=self.s.mistral_chat_model, purpose=purpose,
                           response_id=r.id or new_id(purpose), session_id=session_id,
                           input_text=u.prompt_tokens or 0, output_text=u.completion_tokens or 0))
        try:
            msg = r.choices[0].message
            content = msg.content if msg else None
            out: dict[str, Any] = json.loads(content if isinstance(content, str) else "")
        except (json.JSONDecodeError, IndexError, AttributeError) as e:
            raise ProviderError("mistral", f"bad JSON: {e!r}", retryable=True) from e
        return out

    # ------------------------------------------------------------------ OpenAI moderation (free)
    async def moderate(self, text: str, session_id: uuid.UUID | None = None) -> dict[str, Any] | None:
        try:
            r = await self.openai.moderations.create(model="omni-moderation-latest", input=text[:2000],
                                                     timeout=3.0)
        except Exception as e:  # noqa: BLE001
            log.warning("moderation.failed", error=repr(e)[:200])
            return None
        return r.results[0].model_dump()

    # ------------------------------------------------------------------ Realtime (ADR-0002): calls + usage
    async def create_call(self, sdp: str, session: dict[str, Any]) -> tuple[str, str]:
        """Create a Realtime call from the browser's SDP offer. Returns (call_id, sdp_answer)."""
        raw = await self.openai.realtime.calls.with_raw_response.create(sdp=sdp, session=session)  # type: ignore[arg-type]
        call_id = raw.headers["location"].rstrip("/").split("/")[-1]
        return call_id, raw.parse().text

    async def hangup_call(self, call_id: str) -> None:
        await self.openai.realtime.calls.hangup(call_id)

    async def record_realtime_usage(self, session_id: uuid.UUID, response_id: str, usage: dict[str, Any],
                                    model: str, trusted: bool = True) -> Usage:
        """`response.done.response.usage` from the Realtime API -> ledger row."""
        inp = usage.get("input_token_details") or {}
        out = usage.get("output_token_details") or {}
        cached = inp.get("cached_tokens", 0)
        u = Usage(provider="openai", model=model, purpose="realtime", response_id=response_id,
                  session_id=session_id, input_text=inp.get("text_tokens", 0),
                  input_audio=inp.get("audio_tokens", 0), input_cached=cached,
                  output_text=out.get("text_tokens", 0), output_audio=out.get("audio_tokens", 0),
                  trusted=trusted)
        await record(u)
        return u


_client: MeteredClient | None = None


def get_metered() -> MeteredClient:
    global _client
    if _client is None:
        _client = MeteredClient()
    return _client
