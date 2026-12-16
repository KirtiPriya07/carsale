import pytest

from app.domain.session import stated_name


@pytest.mark.parametrize(("said", "name"), [
    ("My name is Sam", "Sam"),
    ("my name's priya, budget 20k", "Priya"),
    ("Hello, my name is Sam Norway and I want a family car", "Sam Norway"),
    ("My name is O'Brien", "O'Brien"),
    ("my name is not important", None),
    ("what is my name?", None),
    ("I am looking for a family car", None),
    ("My name is <script>alert(1)</script>", None),
])
def test_stated_name(said: str, name: str | None) -> None:
    assert stated_name(said) == name
