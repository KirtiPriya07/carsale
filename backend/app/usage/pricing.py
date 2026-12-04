"""Versioned price table (USD per 1M tokens). cost_usd for every usage_events row is computed from here.

`verified=False` means the figure came from secondary sources, not the provider's own pricing page.
Check https://openai.com/api/pricing and https://mistral.ai/pricing before quoting numbers in the report.
"""

from __future__ import annotations

from dataclasses import dataclass

PRICE_TABLE_VERSION = "2026-12-02"


@dataclass(frozen=True)
class Price:
    input_text: float
    output_text: float
    input_audio: float = 0.0
    output_audio: float = 0.0
    input_cached_text: float = 0.0
    input_cached_audio: float = 0.0
    verified: bool = False


PRICES: dict[str, Price] = {
    # OpenAI Realtime (secondary sources, Dec 2026; see INTERVIEW_PREP §9)
    "gpt-realtime-2.1": Price(input_text=4.0, output_text=16.0, input_audio=32.0, output_audio=64.0,
                              input_cached_text=0.4, input_cached_audio=0.4),
    "gpt-realtime-2.1-mini": Price(input_text=0.6, output_text=2.4, input_audio=10.0, output_audio=20.0,
                                   input_cached_text=0.06, input_cached_audio=0.3),
    "gpt-realtime": Price(input_text=4.0, output_text=16.0, input_audio=32.0, output_audio=64.0,
                          input_cached_text=0.4, input_cached_audio=0.4),
    "gpt-4o-mini": Price(input_text=0.15, output_text=0.6),
    "gpt-4o-mini-transcribe": Price(input_text=1.25, output_text=5.0, input_audio=3.0),
    "omni-moderation-latest": Price(input_text=0.0, output_text=0.0),
    # Mistral
    "mistral-small-latest": Price(input_text=0.1, output_text=0.3),
    "mistral-embed": Price(input_text=0.1, output_text=0.0),
}


def cost_usd(
    model: str,
    *,
    input_text: int = 0,
    input_audio: int = 0,
    input_cached: int = 0,
    output_text: int = 0,
    output_audio: int = 0,
) -> float:
    """Cached tokens are a subset of input tokens in OpenAI usage; bill them at the cached rate."""
    p = PRICES.get(model)
    if p is None:
        return 0.0
    cached_text = min(input_cached, input_text)
    total = (
        (input_text - cached_text) * p.input_text
        + cached_text * p.input_cached_text
        + input_audio * p.input_audio
        + output_text * p.output_text
        + output_audio * p.output_audio
    )
    return round(total / 1_000_000, 6)
