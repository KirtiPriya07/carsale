"""Output guard: spoken-number verification (ADR-0022 point 5).

The assistant's transcript contains numbers as WORDS ("twenty-four thousand four hundred and ninety-five pounds").
`text2num` converts them to digits; any price the assistant states must match tool data (or a number the buyer said).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from text_to_num import alpha2digit

_MONEY = re.compile(r"(?:£\s?(\d[\d,]*(?:\.\d+)?)(?:\s?(k)\b)?)|(?:(\d[\d,]*(?:\.\d+)?)\s?(k)?\s*(?:pounds|quid|gbp))",
                    re.IGNORECASE)
TOLERANCE = 0.03  # "about twenty-five thousand" for £24,995 is fine; £14,995 vs £19,995 is not


def collect_numbers(obj: Any) -> set[int]:
    """Every number in a tool result / profile (prices, mileage, budgets, finance figures...)."""
    out: set[int] = set()
    if isinstance(obj, bool):
        return out
    if isinstance(obj, int | float):
        out.add(int(round(obj)))
    elif isinstance(obj, dict):
        for v in obj.values():
            out |= collect_numbers(v)
    elif isinstance(obj, list | tuple | set):
        for v in obj:
            out |= collect_numbers(v)
    elif isinstance(obj, str):
        out |= {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]{3,}", alpha2digit(obj, "en"))}
    return out


def stated_prices(transcript: str) -> list[int]:
    """Money amounts (>= £1,000) the assistant said."""
    text = alpha2digit(transcript, "en")
    amounts: list[int] = []
    for m in _MONEY.finditer(text):
        raw = (m.group(1) or m.group(3) or "").replace(",", "")
        if not raw:
            continue
        val = float(raw) * (1000 if (m.group(2) or m.group(4)) else 1)
        if val >= 1000:
            amounts.append(int(round(val)))
    return amounts


def unsupported_prices(transcript: str, known: Iterable[int]) -> list[int]:
    known_list = [k for k in known if k >= 500]
    bad = []
    for amount in stated_prices(transcript):
        if not any(abs(amount - k) <= max(TOLERANCE * k, 50) for k in known_list):
            bad.append(amount)
    return bad
