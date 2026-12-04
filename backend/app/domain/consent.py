"""What the buyer actually said decides what may be saved about them; the model only proposes (CLAUDE.md rule 2).

Deliberately strict: a refusal costs one confirming question, a wrong guess renames the buyer or saves a car they
did not ask for.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

_WORD = re.compile(r"[^\W\d_]+(?:['-][^\W\d_]+)*")
SAME_NAME = 0.8  # speech transcripts vary in spelling: "Camila" / "Camilla"
_FILLERS = frozenset({"no", "actually", "sorry", "it", "is", "yes", "yeah", "just", "please", "um", "uh",
                      "oh", "hi", "hello", "hey", "there"})
_INTRODUCES = ("my name is", "my name's", "name is", "call me", "i am", "i'm", "im", "it's", "it is", "this is")

_ASKS_TO_SAVE = re.compile(r"\b(?:save|add|shortlist|bookmark|favou?rites?|keep (?:it|that|this|them|the|both))\b")
_OFFERED = re.compile(r"\b(?:save|saved|add|shortlist|favou?rites?)\b[^.!]*\?")
_YES = re.compile(r"\b(?:yes|yeah|yep|yup|sure|ok|okay|please|go on|go ahead|do it|do that|definitely|absolutely|"
                  r"of course|why not|alright|all right|sounds good|i'd (?:like|love) (?:that|to))\b")
_NO = re.compile(r"\b(?:no(?! problem| worries)|nope|nah|not|don't|dont|do not|never|later)\b")


def _plain(text: str) -> str:
    return text.casefold().replace("’", "'")


def name_given(name: str, buyer_lines: list[str], ava_said: str, current: str | None) -> bool:
    """May `name` be saved? A first name must have been said by the buyer at some point. Replacing a known name needs
    them to give the new one in their latest message: introduced ("call me ..."), on its own, or asked for."""
    wanted = _WORD.findall(_plain(name))
    if not wanted:
        return False
    if current and _plain(current) == _plain(name):
        return True
    for line in buyer_lines[-1:] if current else buyer_lines:
        words = _WORD.findall(_plain(line))
        for i, word in enumerate(words):
            if SequenceMatcher(None, word, wanted[0]).ratio() < SAME_NAME or words[i - 1 : i] == ["not"]:
                continue
            before = " ".join(words[:i])
            if (not current or "name" in _plain(ava_said) or any(f" {before}".endswith(f" {p}") for p in _INTRODUCES)
                    or len([w for w in words if w not in _FILLERS]) <= len(wanted)):
                return True
    return False


def may_save_car(buyer_said: str, ava_said: str) -> bool:
    """May a car go into the favourites? Only on the buyer's request, or their yes to Ava's offer. Liking it is
    neither."""
    said = _plain(buyer_said).replace("why not", "sure")
    if _NO.search(said):
        return False
    return bool(_ASKS_TO_SAVE.search(said) or (_OFFERED.search(_plain(ava_said)) and _YES.search(said)))
