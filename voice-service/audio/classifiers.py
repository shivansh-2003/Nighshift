"""Pure decision logic for the audio layer: no Pipecat, no I/O, no clock.

Everything here takes plain values and returns plain values, so it is unit-tested
in milliseconds (see tests/test_classifiers.py). The Pipecat components in
audio_processing.py call into these functions and act on the result.

Contents:
    normalize, is_backchannel        - bot.py's backchannel test, word lists from settings
    find_phrase, match_emergency     - emergency and always-interrupt phrases
    looks_like_echo                  - the bot's own voice leaking back on speakerphone
    decide_utterance                 - one decision per transcript: ignore / start turn / emergency
    check_caller                     - voicemail and wrong-person detection from a transcript
    classify_answered_by             - Twilio AMD AnsweredBy -> human / machine / unknown
    SilenceMonitor                   - the "are you there?" state machine
    LatencyTracker                   - per-turn latency timings
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Literal, Sequence

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "`": "'"})


def normalize(text: str) -> str:
    """Lower-case, keep letters, digits, spaces and apostrophes, collapse spaces.

    ``"Help!  I'm  NOT safe."`` -> ``"help i'm not safe"``. Hyphens become spaces, so
    "uh-huh" -> "uh huh" (checked as two backchannel words).
    """
    text = text.translate(_APOSTROPHES).lower().replace("-", " ")
    text = re.sub(r"[^\w\s']", " ", text)
    return " ".join(text.split())


def _words(text: str) -> list[str]:
    return [w.strip("'") for w in normalize(text).split() if w.strip("'")]


def is_backchannel(text: str, backchannels: Iterable[str]) -> bool:
    """True if the text holds nothing but listening noises (or nothing at all).

    Same rule as bot.py: hyphens are deleted ("uh-huh" -> "uhhuh", "mm-hmm" -> "mmhmm")
    and apostrophes ignored.
    """
    vocab = {w.replace("'", "") for w in backchannels}
    return all(w.replace("'", "") in vocab for w in _words(text.replace("-", "")))


# ---------------------------------------------------------------------------
# Emergency and interrupt phrases
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Echo guard
# ---------------------------------------------------------------------------


def looks_like_echo(transcript: str, bot_words: Sequence[str], threshold: float = 0.8) -> bool:
    """True if the transcript is mostly words the bot just said (speakerphone echo).

    Needs at least 3 words, so short real replies ("no", "yes stop") are never dropped.
    ``bot_words`` is the text the bot has played in its current turn.
    """
    heard = _words(transcript)
    if len(heard) < 3 or not bot_words:
        return False
    said = set(_words(" ".join(bot_words)))
    if not said:
        return False
    overlap = sum(1 for w in heard if w in said) / len(heard)
    return overlap >= threshold


# ---------------------------------------------------------------------------
# One decision per transcript
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Voicemail and wrong person
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Silence state machine
# ---------------------------------------------------------------------------


class SilenceState(str, Enum):
    LISTENING = "listening"  # normal; the user has spoken since the last prompt
    PROMPTED = "prompted"  # we asked "are you there?" and are waiting
    NO_RESPONSE = "no_response"  # gave up; the call should end and be reported
    ENDED = "ended"


class SilenceOutcome(str, Enum):
    POSSIBLE_EMERGENCY = "possible_emergency"  # someone is on the line but not answering
    MISSED_CALL = "missed_call"  # nobody, or a machine, is on the line


@dataclass(frozen=True)
class SilenceAction:
    """What to do after one idle timeout."""

    kind: Literal["prompt", "give_up"]
    prompt_index: int = 0  # which prompt text to say (kind == "prompt")
    outcome: SilenceOutcome | None = None  # kind == "give_up"
    reason: str = ""


@dataclass
class SilenceMonitor:
    """Counts idle timeouts and decides: prompt again, or give up and why.

    Driven from outside: call :meth:`on_idle` each time the user has been quiet for
    ``silence_prompt_after_s`` after the bot finished speaking, and
    :meth:`on_user_speech` whenever the user says something real.

    Give-up outcome rules, in order:
      1. ``silence_is_emergency`` (SOS calls)          -> POSSIBLE_EMERGENCY
      2. AMD said machine                              -> MISSED_CALL
      3. the user spoke earlier in this call           -> POSSIBLE_EMERGENCY (she went quiet)
      4. the line carried sound (breathing, traffic)   -> POSSIBLE_EMERGENCY (picked up, can't talk)
      5. otherwise (dead air, never spoke)             -> MISSED_CALL
    """

    max_prompts: int = 2
    silence_is_emergency: bool = False
    state: SilenceState = SilenceState.LISTENING
    prompts_sent: int = 0
    user_has_spoken: bool = False
    line_had_audio: bool = False
    answered_by: Literal["human", "machine", "unknown"] = "unknown"
    history: list[str] = field(default_factory=list)

    def on_user_speech(self) -> None:
        """The user said something real: back to listening, prompt count reset."""
        if self.state == SilenceState.ENDED:
            return
        self.user_has_spoken = True
        self.prompts_sent = 0
        self._go(SilenceState.LISTENING)

    def on_line_audio(self, peak_pct: float, live_threshold_pct: float) -> None:
        """Record that the line carried sound above the threshold (not dead air)."""
        if peak_pct >= live_threshold_pct:
            self.line_had_audio = True

    def on_amd(self, answered_by: Literal["human", "machine", "unknown"]) -> None:
        self.answered_by = answered_by

    def on_idle(self) -> SilenceAction | None:
        """One idle timeout passed. Returns the action, or None once ended."""
        if self.state in (SilenceState.NO_RESPONSE, SilenceState.ENDED):
            return None
        if self.prompts_sent < self.max_prompts:
            index = self.prompts_sent
            self.prompts_sent += 1
            self._go(SilenceState.PROMPTED)
            return SilenceAction(kind="prompt", prompt_index=index)
        outcome, reason = self._outcome()
        self._go(SilenceState.NO_RESPONSE)
        return SilenceAction(kind="give_up", outcome=outcome, reason=reason)

    def end(self) -> None:
        self._go(SilenceState.ENDED)

    def _outcome(self) -> tuple[SilenceOutcome, str]:
        if self.silence_is_emergency:
            return SilenceOutcome.POSSIBLE_EMERGENCY, "silent on an SOS call"
        if self.answered_by == "machine":
            return SilenceOutcome.MISSED_CALL, "answered by a machine"
        if self.user_has_spoken:
            return SilenceOutcome.POSSIBLE_EMERGENCY, "user spoke, then went silent"
        if self.line_had_audio:
            return SilenceOutcome.POSSIBLE_EMERGENCY, "line live but user never spoke"
        return SilenceOutcome.MISSED_CALL, "no speech and no sound on the line"

    def _go(self, state: SilenceState) -> None:
        if state != self.state:
            self.history.append(f"{self.state.value}->{state.value}")
        self.state = state


# ---------------------------------------------------------------------------
# Latency per turn
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TurnLatency:
    """Milliseconds from the end of the user's turn to each step of the reply."""

    turn_index: int
    first_token_ms: float | None
    first_audio_ms: float | None
    playback_ms: float | None
    interrupted: bool = False

    def as_metrics(self) -> dict[str, float | int | bool | None]:
        """Flat dict, ready for a JSON log line or Langfuse scores/metadata."""
        return {
            "turn_index": self.turn_index,
            "latency.eot_to_first_token_ms": self.first_token_ms,
            "latency.eot_to_first_audio_ms": self.first_audio_ms,
            "latency.eot_to_playback_ms": self.playback_ms,
            "interrupted": self.interrupted,
        }


class LatencyTracker:
    """Records end-of-turn -> first token -> first audio -> playback, once per turn.

    Timestamps are in nanoseconds (Pipecat's ``FramePushed.timestamp``). Each step is
    recorded only the first time after a turn end. :meth:`finish` returns the result
    when playback starts, or when the turn is interrupted before it does.
    """

    STEPS = ("first_token", "first_audio", "playback")

    def __init__(self) -> None:
        self._turn_index = 0
        self._ended_ns: int | None = None
        self._marks: dict[str, float] = {}

    @property
    def waiting(self) -> bool:
        return self._ended_ns is not None

    def turn_ended(self, ts_ns: int) -> None:
        self._turn_index += 1
        self._ended_ns = ts_ns
        self._marks = {}

    def mark(self, step: str, ts_ns: int) -> float | None:
        """Record a step. Returns its latency in ms the first time, else None."""
        if step not in self.STEPS:
            raise ValueError(f"unknown step {step!r}")
        if self._ended_ns is None or step in self._marks:
            return None
        ms = (ts_ns - self._ended_ns) / 1e6
        self._marks[step] = ms
        return ms

    def finish(self, *, interrupted: bool = False) -> TurnLatency | None:
        """Close the current turn's record. Returns None if no turn was open."""
        if self._ended_ns is None:
            return None
        result = TurnLatency(
            turn_index=self._turn_index,
            first_token_ms=self._marks.get("first_token"),
            first_audio_ms=self._marks.get("first_audio"),
            playback_ms=self._marks.get("playback"),
            interrupted=interrupted,
        )
        self._ended_ns = None
        self._marks = {}
        return result
