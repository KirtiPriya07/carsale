from __future__ import annotations

import pytest

from app.domain.consent import may_save_car, name_given
from app.guard.policy import wants_handoff

OFFER = "Which one do you prefer? Would you like to save it to your favourites?"


@pytest.mark.parametrize("said", ["yes please", "Yeah, go on", "Sure, the Yaris", "why not", "okay do that",
                                  "save the Yaris", "add it to my favourites", "keep that one"])
def test_a_request_or_a_yes_saves(said: str) -> None:
    assert may_save_car(said, OFFER)


@pytest.mark.parametrize("said", ["I really like the first of those", "that one is nice", "no thanks",
                                  "yes but don't save it", "not now", "show me more", ""])
def test_liking_or_declining_does_not(said: str) -> None:
    assert not may_save_car(said, OFFER)


def test_a_yes_to_another_question_does_not_save() -> None:
    assert not may_save_car("yes please", "Would you like a finance example?")


@pytest.mark.parametrize(("name", "said"), [("Sam", "Sam"), ("Priya", "Hi, I'm Priya"), ("Camilla", "it is Camila")])
def test_first_name_the_buyer_said(name: str, said: str) -> None:
    assert name_given(name, [said, "show me SUVs"], "", None)


@pytest.mark.parametrize("said", ["What is my name?", "I want a cheap one", "I'm not Zoe"])
def test_a_name_never_said_is_refused(said: str) -> None:
    assert not name_given("Zoe", [said], "What's your name?", None)


@pytest.mark.parametrize("said", ["I'm not Priya, call me Zoe", "my name is Zoe", "Zoe", "No, it's Zoe"])
def test_a_new_name_replaces_the_old(said: str) -> None:
    assert name_given("Zoe", [said], "", "Priya")


@pytest.mark.parametrize("lines", [["call me Zoe", "show me SUVs"], ["my friend Zoe likes red cars"]])
def test_a_known_name_is_not_replaced_in_passing(lines: list[str]) -> None:
    assert not name_given("Zoe", lines, "What colour do you like?", "Priya")


@pytest.mark.parametrize("said", ["call me", "Can someone call me back?", "call me tomorrow please", "call me, thanks"])
def test_asking_for_a_phone_call(said: str) -> None:
    assert wants_handoff(said)


@pytest.mark.parametrize("said", ["no, call me Camila", "call me Sam"])
def test_giving_a_name_does_not_open_the_callback_form(said: str) -> None:
    assert not wants_handoff(said)
