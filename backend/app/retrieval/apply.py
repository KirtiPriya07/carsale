"""The ONE way a session's search changes (ADR-0039): assistant tools, the buyer's filter controls and the session
start all go through here, so the server state, the grid and the controls cannot disagree.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.search import SearchDelta, SearchState
from app.domain.session import SessionAggregate
from app.protocol.ui import ScreenState, SearchView, SetResults, VehicleCard
from app.repo.vehicles import card_from_row, hero_image, images_for
from app.retrieval.service import SearchResult, search
from app.usage.metered import MeteredClient

UI_RESULTS = 24  # cars rendered in the grid


@dataclass
class Applied:
    result: SearchResult
    requested: SearchState  # what was asked for, before any relaxation
    cards: list[VehicleCard]
    action: SetResults


async def apply_search(db: AsyncSession, agg: SessionAggregate, delta: SearchDelta, metered: MeteredClient, *,
                       semantic_enabled: bool = True, close_overlay: bool = False, highlight: int = 0) -> Applied:
    """Raises ValueError for an invalid change. The aggregate is only touched once retrieval has succeeded."""
    requested = agg.search.apply(delta)
    seen = agg.screen
    res = await search(db, agg.tenant_id, requested, metered, session_id=agg.session_id,
                       semantic_enabled=semantic_enabled)
    top = res.ranked[:UI_RESULTS]
    imgs = await images_for(db, [c.row["model_key"] for c in top])
    cards = [card_from_row(c.row, hero_image(imgs.get(c.row["model_key"]), c.row["colour"]), c.reasons) for c in top]
    agg.search = res.state  # keep the relaxed state so the controls match what's shown
    agg.last_result_ids = [c.id for c in cards]
    agg.last_total = res.total
    # New cars from the assistant put an open car view out of the way. Not the callback form, and not something
    # the buyer opened or closed while the search was running.
    if close_overlay and agg.screen is seen and seen.overlay != "handoff":
        agg.push_history()
        agg.screen = ScreenState(grid_ids=agg.last_result_ids, overlay="none")
    else:
        agg.screen = agg.screen.model_copy(update={"grid_ids": agg.last_result_ids, "focused_id": None,
                                                   "visible_ids": [], "partial_ids": [], "columns": 0})
    action = SetResults(search=SearchView.of(agg.search), vehicles=cards, total=res.total, relaxed=res.relaxed,
                        highlight_ids=agg.last_result_ids[:highlight])
    return Applied(res, requested, cards, action)
