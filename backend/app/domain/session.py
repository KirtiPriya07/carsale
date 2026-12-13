"""Session aggregate (ADR-0019): everything needed to rebuild a conversation's screen and context.

Persisted to session_state / buyer_profiles; held in memory only as a cache while a session is live.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.search import SearchState
from app.protocol.ui import ScreenState

_STATED_NAME = re.compile(
    r"\b(?i:my name(?: is|'s|’s))\s+((?:[^\W\d_]|['’-]){2,30})(?:\s+([A-Z](?:[^\W\d_]|['’-]){1,28}))?"
)
_NOT_NAMES = frozenset({"a", "an", "and", "the", "not", "on", "in", "of", "no", "none", "private", "irrelevant",
                        "spelled", "spelt", "pronounced"})


def stated_name(text: str) -> str | None:
    """The name in an explicit "my name is ..." so saving it never depends on the model calling a tool.
    Other phrasings ("I'm ...", a bare name) are ambiguous and left to the model, checked by consent.name_given."""
    m = _STATED_NAME.search(text)
    if not m or m[1].lower() in _NOT_NAMES:
        return None
    return " ".join(w[0].upper() + w[1:] for w in m.groups() if w)


class BuyerProfileData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, max_length=60)
    budget_total_max: int | None = Field(None, ge=1000, le=500_000)
    budget_monthly_max: int | None = Field(None, ge=50, le=5000)
    colours_preferred: list[str] = Field(default_factory=list, max_length=5)
    colours_avoid: list[str] = Field(default_factory=list, max_length=5)
    body_types: list[str] = Field(default_factory=list, max_length=5)
    fuel: list[str] = Field(default_factory=list, max_length=4)
    transmission: str | None = None
    seats_min: int | None = Field(None, ge=2, le=9)
    must_haves: list[str] = Field(default_factory=list, max_length=8)
    usage_notes: str | None = Field(None, max_length=300)


def forget_needs(profile: BuyerProfileData) -> BuyerProfileData:
    """Start over: everything they were looking for goes, who they are stays."""
    return BuyerProfileData(name=profile.name)


@dataclass
class SessionAggregate:
    session_id: uuid.UUID
    tenant_id: uuid.UUID
    tenant: dict[str, Any]
    search: SearchState = field(default_factory=SearchState)
    screen: ScreenState = field(default_factory=ScreenState)
    shortlist: list[str] = field(default_factory=list)
    profile: BuyerProfileData = field(default_factory=BuyerProfileData)
    last_result_ids: list[str] = field(default_factory=list)  # what the model was last told is on screen
    last_total: int = 0
    ui_history: list[ScreenState] = field(default_factory=list)  # for BACK
    seq: int = 0
    summary: str = ""

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq

    def push_history(self) -> None:
        self.ui_history.append(self.screen.model_copy(deep=True))
        del self.ui_history[:-10]
