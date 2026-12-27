"""Voicemail and wrong-person detection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence

from audio.logic.emergency import find_phrase

CallerVerdict = Literal["voicemail", "wrong_person"]


@dataclass(frozen=True)
class CallerCheck:
    verdict: CallerVerdict
    source: Literal["amd", "transcript"]
    detail: str


def classify_answered_by(answered_by: str | None) -> Literal["human", "machine", "unknown"]:
    """Map Twilio's AMD ``AnsweredBy`` to human / machine / unknown.

    Values: human, machine_start, machine_end_beep, machine_end_silence,
    machine_end_other, fax, unknown.
    """
    if not answered_by:
        return "unknown"
    value = answered_by.strip().lower()
    if value == "human":
        return "human"
    if value.startswith("machine") or value == "fax":
        return "machine"
    return "unknown"


def check_caller(
    text: str,
    *,
    seconds_since_answer: float,
    voicemail_phrases: Sequence[str],
    wrong_person_phrases: Sequence[str],
    voicemail_window_s: float = 20.0,
    user_has_spoken_before: bool = False,
) -> CallerCheck | None:
    """Transcript-based check for a voicemail greeting or the wrong person.

    Voicemail is only looked for in the first ``voicemail_window_s`` seconds and only
    before the user has had a real exchange with the bot, so "I'm not available
    tomorrow" later in a call is not a voicemail. Wrong person is checked any time.
    """
    if seconds_since_answer <= voicemail_window_s and not user_has_spoken_before:
        hit = find_phrase(text, voicemail_phrases)
        if hit:
            return CallerCheck("voicemail", "transcript", hit)
    hit = find_phrase(text, wrong_person_phrases)
    if hit:
        return CallerCheck("wrong_person", "transcript", hit)
    return None
