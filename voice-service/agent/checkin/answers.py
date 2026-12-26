"""Are they fine or in trouble, judged from their words alone. Pure.

The model judges the meaning, this judges the words, and ending the call as safe or as a call for help needs both.
When they disagree we ask again, which costs seconds.
"""

from __future__ import annotations

import re
from typing import Literal

from agent.graph import compact
from audio.logic.emergency import match_emergency
from audio.logic.text import normalize
from audio.settings.words import DEFAULT_EMERGENCY_PHRASES

Question = Literal["okay", "help"]
Meaning = Literal["safe", "help"]
ASK_OKAY = "Are you okay?"
ASK_HELP = "Do you need help?"

# Said to reassure, but full of words that otherwise mean doubt.
REASSURING = re.compile(r"\b(?:don't worry|(?:i )?don't need (?:any |your )?help|no help needed)\b")
DOUBT = re.compile(
    r"\b(?:not|\w+n't|never|but|if|unless|until|except|guess|think|maybe|probably|suppose\w*|hope\w*|almost|"
    r"sort of|kind of|kinda|he|she|he's|she's|they|they're)\b"
)
FINE = r"(?:okay|ok|fine|good|great|safe|alright|all right|well)"
SAFE = re.compile(rf"\b(?:(?:i'm|i am)(?: \w+)? {FINE}|(?:all|all's|everything is|everything's) {FINE})\b")
YES = re.compile(r"(?:yes|yeah|yep|yup|yah|haan)\b")
NO = re.compile(r"(?:no|nope|nah)\b")


def wordsSay(text: str, asked: Question | None) -> Meaning | None:
    """A bare "yes" or "no" only counts as the answer to the question they last heard."""
    said = REASSURING.sub("", normalize(text))
    reassured = said != normalize(text)
    if match_emergency(said, DEFAULT_EMERGENCY_PHRASES, is_final=True):
        return "help"
    doubt = DOUBT.search(said)
    if SAFE.search(said) and not doubt:
        return "safe"
    clauses = [normalize(part) for part in re.split(r"[.?!,;]+", text)]
    yes, no = (any(word.match(clause) for clause in clauses) for word in (YES, NO))
    good, bad = {"okay": (yes, no), "help": (no or reassured, yes)}.get(asked or "", (False, False))
    if bad:
        return "help"
    return "safe" if good and not doubt else None


def questionHeard(heard: str) -> Question | None:
    """The last question that was really played to them."""
    played = compact(heard)
    okay, needHelp = played.rfind(compact(ASK_OKAY)), played.rfind(compact(ASK_HELP))
    if okay == needHelp:  # neither
        return None
    return "okay" if okay > needHelp else "help"
