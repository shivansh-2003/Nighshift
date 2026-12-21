"""The "are you there?" state machine."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Literal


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
