"""Pure ranking logic (no I/O) so it is unit-testable: scoring, diversity, confidence, match reasons.

Findings from the P1 search test drive these choices (INTERVIEW_PREP §9):
- "seven seats" returned four Tourans  -> diversify: at most MAX_PER_MODEL per model in the top results.
- cosine similarities cluster in a tight band (~0.65-0.70) -> confidence is RELATIVE (margin over median).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any

from app.domain.search import SearchState

MAX_PER_MODEL = 2
COLOUR_BONUS = 0.02  # soft preference: small nudge, never a filter
COLOUR_PENALTY = 0.03
CONFIDENCE_MARGIN = 0.015  # top score must stand this far above the candidate median


@dataclass
class Candidate:
    row: dict[str, Any]
    similarity: float | None = None
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)


def score_candidates(cands: list[Candidate], state: SearchState) -> None:
    prefs = state.prefs
    liked = {c.lower() for c in prefs.colours_preferred}
    avoided = {c.lower() for c in prefs.colours_avoid}
    for c in cands:
        base = c.similarity if c.similarity is not None else 0.0
        colour = str(c.row["colour"]).lower()
        if colour in liked:
            base += COLOUR_BONUS
        if colour in avoided:
            base -= COLOUR_PENALTY
        c.score = base


def sort_candidates(cands: list[Candidate], state: SearchState) -> list[Candidate]:
    key_map = {
        "price_asc": lambda c: (c.row["price_gbp"], -c.score),
        "price_desc": lambda c: (-c.row["price_gbp"], -c.score),
        "mileage_asc": lambda c: (c.row["mileage"], -c.score),
        "year_desc": lambda c: (-c.row["year"], -c.score),
    }
    if state.sort in key_map:
        return sorted(cands, key=key_map[state.sort])
    # relevance: semantic score; without a query fall back to newest/lowest mileage (sensible default)
    if state.query:
        return sorted(cands, key=lambda c: (-c.score, c.row["price_gbp"]))
    return sorted(cands, key=lambda c: (-c.score, -c.row["year"], c.row["mileage"]))


def diversify(cands: list[Candidate], max_per_model: int = MAX_PER_MODEL) -> list[Candidate]:
    """Stable: keep order, but push the 3rd+ car of the same model behind all other models."""
    seen: dict[str, int] = {}
    head: list[Candidate] = []
    tail: list[Candidate] = []
    for c in cands:
        k = c.row["model_key"]
        seen[k] = seen.get(k, 0) + 1
        (head if seen[k] <= max_per_model else tail).append(c)
    return head + tail


def confidence(cands: list[Candidate], state: SearchState) -> str:
    """high|low. Without a semantic query, structured matches are exact -> high when non-empty."""
    if not cands:
        return "low"
    if not state.query:
        return "high"
    sims = [c.similarity for c in cands if c.similarity is not None]
    if len(sims) < 3:
        return "high" if sims else "low"
    margin = max(sims) - statistics.median(sims)
    return "high" if margin >= CONFIDENCE_MARGIN else "low"


def match_reasons(c: Candidate, state: SearchState) -> list[str]:
    """Code-computed 'why it fits' (ADR-0022). The model narrates these, it doesn't invent them."""
    r, f = c.row, state.filters
    out: list[str] = []
    if f.price_max:
        under = f.price_max - r["price_gbp"]
        out.append(f"£{r['price_gbp']:,}, £{under:,} under budget" if under > 0 else f"£{r['price_gbp']:,}, on budget")
    if f.transmission:
        out.append(r["transmission"].title())
    if f.seats_min:
        out.append(f"{r['seats']} seats")
    if f.fuel:
        out.append(r["fuel"].title())
    if f.mileage_max:
        out.append(f"{r['mileage']:,} miles")
    if r["colour"].lower() in {x.lower() for x in state.prefs.colours_preferred}:
        out.append(f"In {r['colour'].lower()}, a colour you like")
    if r["fuel"] == "electric" and r.get("ev_range_mi"):
        out.append(f"{r['ev_range_mi']} mile range")
    elif r.get("mpg") and not f.fuel:
        out.append(f"{r['mpg']} mpg")
    if state.query and r.get("ideal_for"):
        out.append("Ideal for " + ", ".join(r["ideal_for"][:2]))
    return out[:5]
