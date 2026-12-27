"""AssemblyAI STT that keeps the sentence that caused an interruption."""

from __future__ import annotations

from typing import Any

from loguru import logger
from pipecat.frames.frames import (
    Frame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.assemblyai.stt import AssemblyAISTTService


class TurnSafeSTT(AssemblyAISTTService):
    """Keeps an interruption from throwing away the sentence that caused it.

    The turn starts on the transcript, so the interruption can find the rest of that
    sentence, or the "user stopped" signal, still queued. Losing the signal leaves the
    turn open, and the next thing the user says can't interrupt. So final transcripts
    and stop proposals are marked non-interruptible.
    """

    def __init__(self, *args: Any, log=None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._log = log or logger

    async def _handle_speech_started(self, message):
        self._log.info("[STT] AssemblyAI detected speech (its voice activity detection)")
        await super()._handle_speech_started(message)

    async def _handle_transcription(self, message):
        kind = "FINAL, says the user is done" if message.end_of_turn else "partial"
        conf = message.end_of_turn_confidence or 0.0
        self._log.info(f"[STT] {kind} (end-of-turn confidence {conf:.2f}): {message.transcript!r}")
        await super()._handle_transcription(message)

    async def push_frame(self, frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM):
        if isinstance(frame, (TranscriptionFrame, ProposedUserStoppedSpeakingFrame)):
            frame.interruptible = False
        await super().push_frame(frame, direction)
