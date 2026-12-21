"""Transcript-based user turn start, backchannel and emergency aware."""

from __future__ import annotations

from typing import Any

from pipecat.frames.frames import (
    Frame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
)
from pipecat.turns.user_start import BaseUserTurnStartStrategy

from audio.logic.decision import Decision, UtteranceDecision, decide_utterance
from audio.pipeline.state import AudioState
from audio.settings.audio import AudioSettings


class TranscriptTurnStartStrategy(BaseUserTurnStartStrategy):
    """Starts a user turn from transcribed words, so coughs and noise never interrupt.

    bot.py's ``BackchannelAwareStartStrategy``, with its rule moved into
    :func:`classifiers.decide_utterance` and its word lists moved into settings:

    * bot talking + only backchannel ("uh-huh")  -> ignored, aggregation reset
    * bot talking + its own words echoed back    -> ignored, aggregation reset
    * emergency phrase or "stop"/"wait"          -> always starts the turn (interrupts)
    * anything else                              -> starts the turn
    """

    def __init__(self, settings: AudioSettings, state: AudioState, log, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._settings = settings
        self._state = state
        self._log = log
        self._turn_open = False

    async def handle_user_turn_started(self):
        self._turn_open = True

    async def handle_user_turn_stopped(self):
        self._turn_open = False

    async def process_frame(self, frame: Frame):
        if isinstance(frame, (TranscriptionFrame, InterimTranscriptionFrame)):
            d = decide(self._settings, self._state, frame)
            agent = "talking" if self._state.bot_speaking else "quiet"
            if d.decision in (Decision.IGNORE_BACKCHANNEL, Decision.IGNORE_ECHO):
                what = "listening noise" if d.decision == Decision.IGNORE_BACKCHANNEL else "own echo"
                self._log.info(f"[DECIDE] agent talking, only {what} {frame.text!r} -> ignore")
                # Drop it, so it doesn't get glued onto the user's next turn.
                await self.trigger_reset_aggregation()
            elif d.interrupts:
                if not self._turn_open:
                    self._log.info(
                        f"[DECIDE] agent {agent}, heard {frame.text!r} ({d.decision.value}) -> start a user turn"
                    )
                await self.report_user_turn_started()


def decide(
    settings: AudioSettings, state: AudioState, frame: TranscriptionFrame | InterimTranscriptionFrame
) -> UtteranceDecision:
    """Apply :func:`decide_utterance` with this call's settings and state."""
    return decide_utterance(
        frame.text,
        bot_speaking=state.bot_speaking,
        is_final=isinstance(frame, TranscriptionFrame),
        backchannels=settings.backchannels,
        emergency_phrases=settings.emergency_phrases,
        interrupt_phrases=settings.interrupt_phrases,
        safe_word=settings.safe_word,
        emergency_on_interim=settings.emergency_on_interim,
        bot_words=state.current_bot_words,
        echo_guard=settings.echo_guard,
        echo_threshold=settings.echo_overlap_threshold,
    )
