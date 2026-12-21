"""Echo guard: the bot's own voice leaking back on speakerphone."""

from __future__ import annotations

from typing import Sequence

from audio.logic.text import words


def looks_like_echo(transcript: str, bot_words: Sequence[str], threshold: float = 0.8) -> bool:
    """True if the transcript is mostly words the bot just said (speakerphone echo).

    Needs at least 3 words, so short real replies ("no", "yes stop") are never dropped.
    ``bot_words`` is the text the bot has played in its current turn.
    """
    heard = words(transcript)
    if len(heard) < 3 or not bot_words:
        return False
    said = set(words(" ".join(bot_words)))
    if not said:
        return False
    overlap = sum(1 for w in heard if w in said) / len(heard)
    return overlap >= threshold
