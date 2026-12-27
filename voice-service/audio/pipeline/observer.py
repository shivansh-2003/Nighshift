"""The call trace, played-words memory and latency metrics."""

from __future__ import annotations

import json
from array import array
from typing import TYPE_CHECKING

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InputAudioRawFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameProcessor

from audio.logic.latency import LatencyTracker

if TYPE_CHECKING:
    from audio.pipeline.layer import AudioProcessing


# Pipecat's own wrappers around the pipeline; leaving them out keeps the trace readable.
PLUMBING = {"Pipeline", "PipelineSource", "PipelineSink", "PipelineWorker", "RTVIProcessor"}


def _stage(processor) -> str:
    return processor.name.split("#")[0]


class TraceObserver(BaseObserver):
    """Watches frames move between stages, writes the bot.py trace, and records:

    * played-words memory: words leaving the output transport have actually been played
    * per-turn latency: end of user turn -> first LLM token -> first TTS audio -> playback
    * interruption hook: words played so far when the bot is cut off
    """

    def __init__(self, audio: "AudioProcessing", output: FrameProcessor) -> None:
        super().__init__()
        self._audio = audio
        self._log = audio.log
        self._output = output
        self._broadcasts: set[int] = set()
        self._speaking = self._replying = False
        self._first_token = self._first_audio = False
        self._latency = LatencyTracker()
        self._mic_ms, self._mic_peak = 0.0, 0

    async def on_push_frame(self, data: FramePushed):
        frame, log, a = data.frame, self._log, self._audio
        hop = f"{_stage(data.source)} -> {_stage(data.destination)}"

        if isinstance(frame, InterruptionFrame):  # every hop, to show it travelling
            if data.first_push and frame.broadcast_sibling_id not in self._broadcasts:
                self._broadcasts.add(frame.id)
                doing = (
                    "cuts off the voice"
                    if self._speaking
                    else "cancels the reply being prepared"
                    if self._replying
                    else "nothing to cancel, the bot was idle"
                )
                log.info(f"[INTERRUPT] sent because a user turn started: {doing}")
                if self._speaking or self._replying:
                    a.state.last_bot_interrupted = True
                    a.hooks_runner.fire(a.hooks.on_interrupt, list(a.state.current_bot_words))
                    self._emit_latency(interrupted=True)
                self._replying = False
            if _stage(data.destination) not in PLUMBING:
                log.info(f"[INTERRUPT]   {hop} ({data.direction.name.lower()})")
            return

        if isinstance(frame, TTSTextFrame) and data.source is self._output:
            a.state.current_bot_words.append(frame.text)
        if not data.first_push or frame.broadcast_sibling_id in self._broadcasts:
            return
        if frame.broadcast_sibling_id is not None:
            self._broadcasts.add(frame.id)

        if isinstance(frame, InputAudioRawFrame):
            if not a.settings.trace_mic:
                return
            samples = array("h", frame.audio)
            self._mic_ms += 1000 * len(samples) / (frame.sample_rate * frame.num_channels)
            self._mic_peak = max(self._mic_peak, max(map(abs, samples), default=0))
            if self._mic_ms >= 1000:
                log.info(
                    f"[MIC] 1 s of audio at {frame.sample_rate} Hz, loudest point {100 * self._mic_peak / 32768:.0f}%"
                )
                self._mic_ms, self._mic_peak = 0.0, 0
        elif isinstance(frame, ProposedUserStartedSpeakingFrame):
            log.info(f"[TURN] {_stage(data.source)} proposes: user started speaking")
        elif isinstance(frame, ProposedUserStoppedSpeakingFrame):
            log.info(f"[TURN] {_stage(data.source)} proposes: user stopped speaking")
        elif isinstance(frame, UserStartedSpeakingFrame):
            a.state.user_turn_open = True
            log.info("[TURN] ===== user turn STARTED =====")
        elif isinstance(frame, UserStoppedSpeakingFrame):
            a.state.user_turn_open = False
            self._latency.turn_ended(data.timestamp)
            log.info("[TURN] ===== user turn ENDED =====")
        elif isinstance(frame, LLMContextFrame) and _stage(data.source) == "LLMUserAggregator":
            self._replying = True
            log.info(f"[LLM] request sent with {len(frame.context.messages)} messages")
        elif isinstance(frame, LLMFullResponseStartFrame):
            self._first_token = True
            log.info("[LLM] reply started")
        elif isinstance(frame, LLMTextFrame) and self._first_token:
            self._first_token = False
            log.info(f"[LLM] first words written{self._since('first_token', data)}")
        elif isinstance(frame, LLMFullResponseEndFrame):
            log.info("[LLM] reply finished writing")
        elif isinstance(frame, TTSStartedFrame):
            self._first_audio = True
            log.info("[TTS] started turning text into speech")
        elif isinstance(frame, TTSAudioRawFrame) and self._first_audio:
            self._first_audio = False
            log.info(f"[TTS] first audio received{self._since('first_audio', data)}")
        elif isinstance(frame, TTSStoppedFrame):
            log.info("[TTS] finished")
        elif isinstance(frame, BotStartedSpeakingFrame):
            self._speaking = True
            a.state.bot_speaking = True
            a.state.current_bot_words = []
            a.state.last_bot_interrupted = False
            log.info(f"[BOT] started playing audio{self._since('playback', data)}")
            self._emit_latency(interrupted=False)
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._speaking = self._replying = False
            a.state.bot_speaking = False
            a.state.last_played_words = list(a.state.current_bot_words)
            log.info(f"[BOT] stopped playing. Words played: {' '.join(a.state.last_played_words) or '(none)'}")
            a.state.current_bot_words = []

    def _since(self, step: str, data: FramePushed) -> str:
        ms = self._latency.mark(step, data.timestamp)
        return "" if ms is None else f" (+{ms:.0f} ms after end of turn)"

    def _emit_latency(self, *, interrupted: bool) -> None:
        result = self._latency.finish(interrupted=interrupted)
        if result is None:
            return
        a = self._audio
        a.state.last_turn_latency = result
        a.log.info(f"[METRIC] {json.dumps({**a.trace_attributes(), **result.as_metrics()})}")
        a.hooks_runner.fire(a.hooks.on_turn_metrics, result)
