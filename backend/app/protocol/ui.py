"""UI Protocol v1 (docs/UI_PROTOCOL.md, ADR-0017). SOURCE OF TRUTH for the AI <-> UI contract.

Pydantic -> JSON Schema (scripts/gen_protocol.py) -> TypeScript + zod in frontend/src/lib/generated/.
Never hand-write these types on the frontend.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.search import Filters, SearchDelta, SearchState, Sort

PROTOCOL_VERSION: Literal[1] = 1


class _M(BaseModel):
    # Fields with defaults are ALWAYS sent by the server, so the generated TS types mark them required.
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)


# ----------------------------------------------------------------------------- shared shapes
class SearchView(_M):
    """The whole search as the filter controls show it. Colour preferences only re-rank, so they have no control."""

    filters: Filters = Field(default_factory=Filters)
    query: str | None = Field(None, max_length=200)
    sort: Sort = "relevance"

    @classmethod
    def of(cls, s: SearchState) -> SearchView:
        return cls(filters=s.filters.model_copy(deep=True), query=s.query, sort=s.sort)

    def as_delta(self) -> SearchDelta:
        """Replace every filter with this view's (the browser's controls are handed over to a session)."""
        return SearchDelta(set=Filters(**self.filters.model_dump()), query=self.query,
                           clear_query=not self.query, sort=self.sort)


class VehicleCard(_M):
    """What a tile renders. Facts come from the DB by id, never from model text (ADR-0022)."""

    id: str = Field(pattern=r"^V\d{3}$")
    make: str
    model: str
    variant: str
    year: int
    price_gbp: int
    mileage: int
    fuel: str
    transmission: str
    body_type: str
    colour: str
    seats: int
    image: str
    status: Literal["available", "reserved", "sold"] = "available"
    reasons: list[str] = Field(default_factory=list)


class DiffRow(_M):
    label: str
    values: list[str]  # aligned with the compared ids
    best_index: int | None = None  # code-computed "winner" for this row


class ScreenState(_M):
    """Server mirror of what the user actually sees (updated only from acks/events)."""

    grid_ids: list[str] = Field(default_factory=list)
    overlay: Literal["none", "detail", "compare", "gallery", "selection", "handoff"] = "none"
    overlay_ids: list[str] = Field(default_factory=list)
    gallery_tab: Literal["interior", "exterior"] | None = None
    focused_id: str | None = None
    # the layout as the browser reports it, so "second from the left" means what the buyer sees
    visible_ids: list[str] = Field(default_factory=list)  # grid cars on their screen now, in grid order
    partial_ids: list[str] = Field(default_factory=list)  # those of them that are cut off
    columns: int = 0  # cars per row; 0 = not measured since the results last changed


# ----------------------------------------------------------------------------- action payloads
class SearchPending(_M):
    type: Literal["SEARCH_PENDING"] = "SEARCH_PENDING"


class SetResults(_M):
    type: Literal["SET_RESULTS"] = "SET_RESULTS"
    search: SearchView
    vehicles: list[VehicleCard]
    total: int
    relaxed: list[str] = Field(default_factory=list)
    highlight_ids: list[str] = Field(default_factory=list, max_length=3)


class FocusVehicle(_M):
    type: Literal["FOCUS_VEHICLE"] = "FOCUS_VEHICLE"
    id: str


class OpenDetail(_M):
    type: Literal["OPEN_DETAIL"] = "OPEN_DETAIL"
    id: str


class OpenCompare(_M):
    type: Literal["OPEN_COMPARE"] = "OPEN_COMPARE"
    ids: list[str] = Field(min_length=2, max_length=3)
    rows: list[DiffRow]


class OpenGallery(_M):
    type: Literal["OPEN_GALLERY"] = "OPEN_GALLERY"
    id: str
    tab: Literal["interior", "exterior"]
    index: int = 0


class ShortlistSet(_M):
    type: Literal["SHORTLIST_SET"] = "SHORTLIST_SET"
    ids: list[str]


class FinanceExample(_M):
    label: str
    price_gbp: int
    deposit_gbp: int
    term_months: int
    apr_percent: float
    monthly_gbp: int
    total_payable_gbp: int
    disclaimer: str


class OpenSelection(_M):
    type: Literal["OPEN_SELECTION"] = "OPEN_SELECTION"
    id: str
    finance: FinanceExample


class OpenHandoffForm(_M):
    type: Literal["OPEN_HANDOFF_FORM"] = "OPEN_HANDOFF_FORM"
    reason: str
    vehicle_id: str | None = None


class CloseOverlay(_M):
    type: Literal["CLOSE_OVERLAY"] = "CLOSE_OVERLAY"


class Back(_M):
    type: Literal["BACK"] = "BACK"


class AssistantMessage(_M):
    """Text-mode reply (voice mode streams captions over the WebRTC data channel instead)."""

    type: Literal["ASSISTANT_MESSAGE"] = "ASSISTANT_MESSAGE"
    message_id: str
    text: str
    final: bool = True  # False while the reply is still streaming; later messages replace it by id


class ToolActivity(_M):
    """What the assistant is doing right now, so a wait is never a bare "thinking"."""

    type: Literal["TOOL_ACTIVITY"] = "TOOL_ACTIVITY"
    call_id: str
    name: str  # tool name; the browser owns the wording
    state: Literal["running", "done", "failed"]


class Notice(_M):
    type: Literal["NOTICE"] = "NOTICE"
    kind: Literal["budget_warning", "ended", "degraded", "maintenance", "handoff", "info", "rotate", "paused",
                  "to_text"]
    message: str


class Snapshot(_M):
    type: Literal["SNAPSHOT"] = "SNAPSHOT"
    screen: ScreenState
    search: SearchView
    vehicles: list[VehicleCard]
    total: int
    shortlist: list[str]
    captions: list[dict[str, str]] = Field(default_factory=list, max_length=30)
    last_seq: int


Payload = Annotated[
    SearchPending | SetResults | FocusVehicle | OpenDetail | OpenCompare | OpenGallery | ShortlistSet
    | OpenSelection | OpenHandoffForm | CloseOverlay | Back | AssistantMessage | ToolActivity | Notice | Snapshot,
    Field(discriminator="type"),
]


# ----------------------------------------------------------------------------- envelopes
class CausedBy(_M):
    tool_call_id: str | None = None
    user_event_cseq: int | None = None


class UIAction(_M):
    v: Literal[1] = PROTOCOL_VERSION
    kind: Literal["ui.action"] = "ui.action"
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    session_id: str
    seq: int
    source: Literal["agent", "user", "system"]
    mode: Literal["apply", "suggest"] = "apply"
    caused_by: CausedBy = Field(default_factory=CausedBy)
    caption: str | None = None
    payload: Payload
    ts: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


# Surfaces used for conflict detection (user action vs agent action on the same surface -> suggest).
def surface_of(p: BaseModel) -> Literal["grid", "overlay", "none"]:
    t = getattr(p, "type", "")
    if t in ("SET_RESULTS", "FOCUS_VEHICLE"):
        return "grid"
    if t in ("OPEN_DETAIL", "OPEN_COMPARE", "OPEN_GALLERY", "OPEN_SELECTION", "CLOSE_OVERLAY", "BACK"):
        return "overlay"
    return "none"


# ----------------------------------------------------------------------------- client -> server
class UIEvent(_M):
    kind: Literal["ui.event"] = "ui.event"
    cseq: int = Field(ge=0)
    type: Literal["click_vehicle", "open_compare", "open_gallery",
                  "close_overlay", "shortlist_toggle", "engaged", "suggestion_accept", "suggestion_dismiss",
                  "voice_ready", "mic_state", "latency", "viewport"]
    payload: dict[str, str | int | bool | list[str] | None] = Field(default_factory=dict)


class UISearch(_M):
    """The buyer used a filter control."""

    kind: Literal["ui.search"] = "ui.search"
    cseq: int = Field(ge=0)
    delta: SearchDelta


class UIAck(_M):
    kind: Literal["ui.ack"] = "ui.ack"
    seq: int
    status: Literal["applied", "deferred", "rejected"]
    reason: str | None = None


class UIHello(_M):
    kind: Literal["ui.hello"] = "ui.hello"
    last_seq: int = 0


class UIHeartbeat(_M):
    kind: Literal["ui.heartbeat"] = "ui.heartbeat"


ClientMessage = Annotated[UIEvent | UISearch | UIAck | UIHello | UIHeartbeat, Field(discriminator="kind")]
