"""Watches every transcript and acts before the end of the turn."""

from __future__ import annotations

from array import array
from typing import TYPE_CHECKING, Any

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from audio.logic.caller import check_caller
from audio.logic.decision import Decision
from audio.pipeline.turn import decide

if TYPE_CHECKING:
    from audio.pipeline.layer import AudioProcessing


class AudioGuard(FrameProcessor):
    """Sits right after STT. Watches every transcript and acts *before* end of turn.

    * Emergency phrase (partial or final) -> sets ``state.emergency``, interrupts the bot
      if it is talking, and fires ``on_emergency`` at once. It does not wait for
      AssemblyAI's end-of-turn: the agent learns within one partial transcript.
    * Voicemail greeting / wrong person -> fires ``on_voicemail`` once.
    * Real speech -> tells the silence monitor the user is there.
    * Mic loudness -> tells the silence monitor whether the line is live or dead air.

    All frames pass through unchanged.
    """

    def __init__(self, audio: "AudioProcessing", **kwargs: Any) -> None:
        super().__init__(name="AudioGuard", **kwargs)
        self._audio = audio
        self._seen_emergency_texts: set[str] = set()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        a = self._audio
        if isinstance(frame, BotStartedSpeakingFrame):
            a.state.bot_speaking = True
        elif isinstance(frame, BotStoppedSpeakingFrame):
            a.state.bot_speaking = False
        elif isinstance(frame, InputAudioRawFrame):
            a.silence.on_line_audio(_peak_pct(frame), a.settings.live_line_peak_pct)
        elif isinstance(frame, (TranscriptionFrame, InterimTranscriptionFrame)):
            await self._on_transcript(frame)
        await self.push_frame(frame, direction)

    async def _on_transcript(self, frame: TranscriptionFrame | InterimTranscriptionFrame) -> None:
        a = self._audio
        d = decide(a.settings, a.state, frame)
        if d.decision == Decision.EMERGENCY and d.emergency is not None:
            key = f"{d.emergency.phrase}|{frame.text.strip().lower()}"
            if key not in self._seen_emergency_texts:  # partials repeat; report each once
                self._seen_emergency_texts.add(key)
                if a.state.bot_speaking:
                    await self.broadcast_interruption()
                await a.handle_emergency(d.emergency)
        if d.decision in (Decision.START_TURN, Decision.FORCE_INTERRUPT, Decision.EMERGENCY):
            if isinstance(frame, TranscriptionFrame):
                if a.caller_check_pending():
                    result = check_caller(
                        frame.text,
                        seconds_since_answer=a.state.seconds_since_start(),
                        voicemail_phrases=a.settings.voicemail_phrases,
                        wrong_person_phrases=a.settings.wrong_person_phrases,
                        voicemail_window_s=a.settings.voicemail_window_s,
                        user_has_spoken_before=a.state.user_has_spoken,
                    )
                    if result:
                        await a.handle_caller_check(result)
                a.state.user_has_spoken = True
            a.silence.on_user_speech()


def _peak_pct(frame: InputAudioRawFrame) -> float:
    samples = array("h", frame.audio)
    peak = max(map(abs, samples), default=0)
    return 100 * peak / 32768
