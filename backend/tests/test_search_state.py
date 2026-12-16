import pytest
from pydantic import ValidationError

from app.domain.search import SearchState


def test_delta_sets_and_keeps_previous_constraints() -> None:
    s = SearchState().apply_delta(set_={"price_max": 25000, "body_types": ["suv"]})
    s2 = s.apply_delta(set_={"transmission": "automatic"})
    assert s2.filters.price_max == 25000  # not forgotten (the reason deltas exist, ADR-0014)
    assert s2.filters.body_types == ["suv"]
    assert s2.filters.transmission == "automatic"


def test_mind_change_overrides() -> None:
    s = SearchState().apply_delta(set_={"fuel": ["diesel"]})
    assert s.apply_delta(set_={"fuel": ["petrol"]}).filters.fuel == ["petrol"]


def test_unset_resets_to_default() -> None:
    s = SearchState().apply_delta(set_={"price_max": 20000, "makes": ["bmw"]})
    s2 = s.apply_delta(unset=["price_max", "makes"])
    assert s2.filters.price_max is None and s2.filters.makes == []


def test_makes_are_normalised() -> None:
    assert SearchState().apply_delta(set_={"makes": [" bmw ", "ford"]}).filters.makes == ["Bmw", "Ford"]


def test_colours_are_plain_stock_colours() -> None:
    s = SearchState().apply_delta(set_={"colours": ["Matt Black", "gray", "black"]})
    assert s.filters.colours == ["black", "grey"]
    assert [c["label"] for c in s.active_chips()] == ["Black", "Grey"]


@pytest.mark.parametrize("bad", [{"price_max": -5}, {"fuel": ["steam"]}, {"seats_min": 40}, {"colour": "red"}])
def test_invalid_args_are_rejected(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SearchState().apply_delta(set_=bad)


def test_unknown_unset_key_rejected() -> None:
    with pytest.raises(ValueError):
        SearchState().apply_delta(unset=["nonsense"])


def test_query_persists_until_cleared() -> None:
    s = SearchState().apply_delta(query="good for a dog")
    assert s.apply_delta(set_={"price_max": 20000}).query == "good for a dog"
    assert s.apply_delta(clear_query=True).query is None


def test_chips() -> None:
    s = SearchState().apply_delta(set_={"price_max": 25000, "transmission": "automatic"}, query="family")
    labels = [c["label"] for c in s.active_chips()]
    assert "Under £25,000" in labels and "Automatic" in labels and "“family”" in labels


def test_enum_values_are_case_insensitive() -> None:
    s = SearchState().apply_delta(
        set_={"transmission": "Automatic", "fuel": ["Petrol", " DIESEL "], "body_types": ["SUV"]})
    assert s.filters.transmission == "automatic"
    assert s.filters.fuel == ["petrol", "diesel"]
    assert s.filters.body_types == ["suv"]


@pytest.mark.parametrize("raw,expected", [(20, 20000), ("20k", 20000), ("£20,000", 20000), ("25 grand", 25000),
                                          (20000, 20000), (900_000, 500_000)])
def test_price_is_coerced(raw: object, expected: int) -> None:
    assert SearchState().apply_delta(set_={"price_max": raw}).filters.price_max == expected


def test_price_range_and_relaxation_order() -> None:
    f = SearchState().apply_delta(set_={"price_min": "15k", "price_max": 20}).filters
    assert (f.price_min, f.price_max) == (15000, 20000)


def test_update_search_args_tolerate_flat_filters_and_colours() -> None:
    from app.tools.catalog_tools import UpdateSearchArgs

    a = UpdateSearchArgs.model_validate({"price_max": 20, "colours_preferred": ["blue"],
                                         "unset": ["colours_preferred", "fuel"]})
    assert a.set is not None and a.set.price_max == 20000
    assert a.unset == ["fuel"]


def test_a_body_style_sent_as_a_category_does_not_lose_electric_and_hybrid_cars() -> None:
    f = SearchState().apply_delta(set_={"categories": ["SUV", "sports_luxury"]}).filters
    assert f.body_types == ["suv"] and f.categories == ["sports_luxury"]
    g = SearchState().apply_delta(set_={"categories": ["ev"], "body_types": ["suv"]}).filters
    assert g.fuel == ["electric"] and g.body_types == ["suv"] and g.categories == []

