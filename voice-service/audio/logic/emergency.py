"""Emergency and always-interrupt phrases, with negation handling."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from audio.logic.text import normalize

# A negation just before an emergency word cancels it: "I don't need help",
# "I'm not in danger". "no" is left out on purpose: "no, help!" must still count.
_NEGATIONS = frozenset({"not", "don't", "dont", "doesn't", "doesnt", "never", "didn't", "didnt"})


_NEGATION_WINDOW = 3  # words before the match that are checked


def find_phrase(text: str, phrases: Sequence[str]) -> str | None:
    """Return the first phrase found in ``text`` on word boundaries, longest phrases first.

    Phrases that start with a negation themselves ("i'm not safe") are matched as is.
    Other phrases are skipped when a negation sits in the few words before them.
    """
    norm = normalize(text)
    if not norm:
        return None
    for phrase in sorted({normalize(p) for p in phrases if p.strip()}, key=len, reverse=True):
        for m in re.finditer(rf"(?<![\w']){re.escape(phrase)}(?![\w'])", norm):
            before = norm[: m.start()].split()[-_NEGATION_WINDOW:]
            phrase_has_negation = any(w in _NEGATIONS for w in phrase.split())
            if not phrase_has_negation and any(w in _NEGATIONS for w in before):
                continue
            return phrase
    return None


@dataclass(frozen=True)
class EmergencyMatch:
    """An emergency phrase heard in a transcript."""

    phrase: str
    text: str
    is_final: bool
    via_safe_word: bool = False


def match_emergency(
    text: str,
    emergency_phrases: Sequence[str],
    *,
    is_final: bool,
    safe_word: str | None = None,
) -> EmergencyMatch | None:
    """Return an :class:`EmergencyMatch` if the text holds an emergency phrase or the safe word."""
    if safe_word and safe_word.strip():
        hit = find_phrase(text, [safe_word])
        if hit:
            return EmergencyMatch(phrase=hit, text=text, is_final=is_final, via_safe_word=True)
    hit = find_phrase(text, emergency_phrases)
    if hit:
        return EmergencyMatch(phrase=hit, text=text, is_final=is_final)
    return None
