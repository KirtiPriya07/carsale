"""What the buyer plainly asked for, read by code so it happens even if the model only says it did (CLAUDE.md rule 2).

Narrow on purpose: "forget the price limit" or "reset the budget" is one filter and stays the model's job.
"""

from __future__ import annotations

import re

_THINGS = r"(?:filters?|selections?|options?|preferences?|choices|criteria|search(?:es)?)"
_VERB = r"(?:reset|clear|remove|delete|wipe|drop|forget|scrap|cancel|undo|get rid of)"
_RESET = re.compile(
    rf"\b{_VERB}(?: out| off)?(?: (?:absolutely|literally|just))? (?:everything\b|(?:all|every)"
    rf"(?: (?:of|the|my|those|these|previous|other|earlier|old|current|selected|search))* {_THINGS}\b)"
    r"|\b(?:reset|clear|wipe)(?: out)?(?: (?:the|my|these|those))? (?:filters|selections?|search|preferences)\b"
    r"|\bstart(?:ing)? (?:over|afresh|fresh|again from)\b|\b(?:let's|can we|could we) start again\b"
    r"|\bfrom scratch\b|\bclean slate\b",
    re.IGNORECASE,
)
# a partial reset ("everything except my budget") or a list other than the search is left to the model
_PARTIAL = re.compile(r"\b(?:except|apart from|other than|but keep|but not|shortlist|favou?rites?)\b", re.IGNORECASE)
_NEGATED = re.compile(r"\b(?:don't|dont|do not|never|without)\b[^.?!,]{0,20}$", re.IGNORECASE)


def wants_reset(text: str) -> bool:
    said = text.replace("\u2019", "'")
    m = _RESET.search(said)
    return bool(m and not _PARTIAL.search(said) and not _NEGATED.search(said[: m.start()]))
