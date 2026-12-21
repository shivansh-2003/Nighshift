"""Text normalising and the backchannel test."""

from __future__ import annotations

import re
from typing import Iterable

_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "`": "'"})


def normalize(text: str) -> str:
    """Lower-case, keep letters, digits, spaces and apostrophes, collapse spaces.

    ``"Help!  I'm  NOT safe."`` -> ``"help i'm not safe"``. Hyphens become spaces, so
    "uh-huh" -> "uh huh" (checked as two backchannel words).
    """
    text = text.translate(_APOSTROPHES).lower().replace("-", " ")
    text = re.sub(r"[^\w\s']", " ", text)
    return " ".join(text.split())


def words(text: str) -> list[str]:
    return [w.strip("'") for w in normalize(text).split() if w.strip("'")]


def is_backchannel(text: str, backchannels: Iterable[str]) -> bool:
    """True if the text holds nothing but listening noises (or nothing at all).

    Same rule as bot.py: hyphens are deleted ("uh-huh" -> "uhhuh", "mm-hmm" -> "mmhmm")
    and apostrophes ignored.
    """
    vocab = {w.replace("'", "") for w in backchannels}
    return all(w.replace("'", "") in vocab for w in words(text.replace("-", "")))
