"""One decision per transcript: ignore, start a turn, interrupt or emergency."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Sequence

from audio.logic.echo import looks_like_echo
from audio.logic.emergency import EmergencyMatch, find_phrase, match_emergency
from audio.logic.text import is_backchannel, normalize


class Decision(str, Enum):
    """What to do with one transcript (partial or final)."""

    EMPTY = "empty"  # nothing said
    IGNORE_BACKCHANNEL = "ignore_backchannel"  # "uh-huh" while the bot talks
    IGNORE_ECHO = "ignore_echo"  # the bot's own voice
    START_TURN = "start_turn"  # ordinary speech: start (or keep) the user turn
    FORCE_INTERRUPT = "force_interrupt"  # "stop", "wait": cut the bot off
    EMERGENCY = "emergency"  # "help": cut off, raise the flag, tell the agent now


@dataclass(frozen=True)
class UtteranceDecision:
    decision: Decision
    emergency: EmergencyMatch | None = None
    phrase: str | None = None

    @property
    def interrupts(self) -> bool:
        """Whether this transcript should stop the bot if it is talking."""
        return self.decision in (Decision.START_TURN, Decision.FORCE_INTERRUPT, Decision.EMERGENCY)


def decide_utterance(
    text: str,
    *,
    bot_speaking: bool,
    is_final: bool,
    backchannels: Iterable[str],
    emergency_phrases: Sequence[str],
    interrupt_phrases: Sequence[str] = (),
    safe_word: str | None = None,
    emergency_on_interim: bool = True,
    bot_words: Sequence[str] = (),
    echo_guard: bool = True,
    echo_threshold: float = 0.8,
) -> UtteranceDecision:
    """Decide what one transcript means. Order matters and is the safety rule:

    1. Emergency first: an emergency phrase wins over everything, even while the bot
       talks and even if the rest is backchannel ("okay help").
    2. Then always-interrupt words ("stop", "wait").
    3. Then echo of the bot's own words, only while the bot talks.
    4. Then backchannels, only while the bot talks.
    5. Anything else starts a user turn.
    """
    if not normalize(text):
        return UtteranceDecision(Decision.EMPTY)

    if is_final or emergency_on_interim:
        em = match_emergency(text, emergency_phrases, is_final=is_final, safe_word=safe_word)
        if em:
            return UtteranceDecision(Decision.EMERGENCY, emergency=em, phrase=em.phrase)

    hit = find_phrase(text, interrupt_phrases) if interrupt_phrases else None
    if hit:
        return UtteranceDecision(Decision.FORCE_INTERRUPT, phrase=hit)

    if bot_speaking:
        if echo_guard and looks_like_echo(text, bot_words, echo_threshold):
            return UtteranceDecision(Decision.IGNORE_ECHO)
        if is_backchannel(text, backchannels):
            return UtteranceDecision(Decision.IGNORE_BACKCHANNEL)

    # Quiet bot: any word, even "um", starts the turn (bot.py's rule).
    return UtteranceDecision(Decision.START_TURN)
