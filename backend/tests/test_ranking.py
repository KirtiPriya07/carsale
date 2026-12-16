from app.domain.search import Preferences, SearchState
from app.retrieval.ranking import Candidate, confidence, diversify, match_reasons, score_candidates, sort_candidates


def _c(sid: str, model_key: str, sim: float | None = None, colour: str = "Grey", price: int = 15000) -> Candidate:
    return Candidate(row={"short_id": sid, "model_key": model_key, "colour": colour, "price_gbp": price,
                          "year": 2021, "mileage": 30000, "transmission": "automatic", "seats": 5,
                          "fuel": "petrol", "mpg": 45.0, "ev_range_mi": None, "ideal_for": ["families"]},
                     similarity=sim)


def test_diversify_caps_same_model_in_head() -> None:
    cands = [_c("V1", "vw-touran"), _c("V2", "vw-touran"), _c("V3", "vw-touran"), _c("V4", "skoda-kodiaq")]
    order = [c.row["short_id"] for c in diversify(cands, max_per_model=2)]
    assert order == ["V1", "V2", "V4", "V3"]  # 3rd Touran pushed behind the Kodiaq


def test_colour_is_soft_preference() -> None:
    state = SearchState(query="x", prefs=Preferences(colours_preferred=["blue"], colours_avoid=["white"]))
    cands = [_c("W", "a", 0.70, "White"), _c("G", "b", 0.69, "Grey"), _c("B", "c", 0.68, "Blue")]
    score_candidates(cands, state)
    order = [c.row["short_id"] for c in sort_candidates(cands, state)]
    assert order == ["B", "G", "W"]
    assert len(order) == 3  # avoided colour is pushed down, never removed


def test_confidence_is_relative_not_absolute() -> None:
    state = SearchState(query="x")
    tight = [_c(str(i), str(i), 0.66 + i * 0.001) for i in range(6)]  # all similar -> ambiguous
    assert confidence(tight, state) == "low"
    clear = [_c("top", "t", 0.72)] + [_c(str(i), str(i), 0.66) for i in range(5)]
    assert confidence(clear, state) == "high"
    assert confidence([], state) == "low"
    assert confidence(tight, SearchState()) == "high"  # pure filters are exact


def test_match_reasons_computed_from_facts() -> None:
    state = SearchState().apply_delta(set_={"price_max": 20000, "transmission": "automatic"})
    reasons = match_reasons(_c("V1", "a", price=14995), state)
    assert "£14,995, £5,005 under budget" in reasons
    assert "Automatic" in reasons


def test_sort_price_asc() -> None:
    state = SearchState(sort="price_asc")
    cands = [_c("A", "a", price=20000), _c("B", "b", price=9000)]
    score_candidates(cands, state)
    assert [c.row["short_id"] for c in sort_candidates(cands, state)] == ["B", "A"]
