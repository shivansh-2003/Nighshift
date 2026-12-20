"""NightShift audio processing layer (English only).

Layers inside one Pipecat pipeline (logical layers, not network hops):

    transport  <->  audio processing  <->  agent processing  <->  context layer

The audio layer owns everything between raw audio and text: STT, turn taking,
backchannels, emergency words, silence, voicemail, TTS, latency metrics and the
call's start and end. The agent layer owns the LLM, the prompt and the tools. It
builds an :class:`AudioSettings` from the context layer's call context, hands it to
:class:`AudioProcessing`, and slots its own processors between the audio layer's
input and output halves::

    audio = AudioProcessing(AudioSettings.for_call(call_context), hooks=AudioHooks(...))
    pipeline = Pipeline([
        transport.input(),
        *audio.input_processors(),     # STT, AudioGuard
        user_aggregator,               # built with audio.user_aggregator_params()
        llm,                           # agent layer
        *audio.output_processors(),    # TTS
        transport.output(),
        assistant_aggregator,          # after output: only words actually played are saved
    ])
    worker = PipelineWorker(pipeline, params=audio.pipeline_params(), observers=[audio.observer(transport.output())])
    audio.attach(worker=worker, transport=transport, user_aggregator=user_aggregator,
                 assistant_aggregator=assistant_aggregator, context=context)

What the agent reads from the audio layer: ``audio.state.bot_speaking``,
``audio.state.last_played_words``, ``audio.state.emergency`` (flag + event), and the
hooks in :class:`AudioHooks`. What it can ask: ``audio.say()``, ``audio.end_call()``,
``audio.on_amd_result()``.

Verified against pipecat-ai 1.19.0.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from array import array
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from loguru import logger
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InterimTranscriptionFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMRunFrame,
    LLMTextFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.pipeline.worker import PipelineParams
from pipecat.processors.aggregators.llm_response_universal import LLMUserAggregatorParams
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.assemblyai.stt import AssemblyAISTTService
from pipecat.services.assemblyai.tts import AssemblyAITTSService
from pipecat.transports.base_transport import TransportParams
from pipecat.turns.user_start import BaseUserTurnStartStrategy
from pipecat.turns.user_stop import ExternalUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

try:  # package import (voice-service/audio as a package) or flat import (tests, example)
    from .audio_settings import AudioSettings
    from .classifiers import (
        CallerCheck,
        Decision,
        EmergencyMatch,
        LatencyTracker,
        SilenceAction,
        SilenceMonitor,
        TurnLatency,
        UtteranceDecision,
        check_caller,
        classify_answered_by,
        decide_utterance,
    )
except ImportError:  # pragma: no cover
    from audio_settings import AudioSettings  # type: ignore[no-redef]
    from classifiers import (  # type: ignore[no-redef]
        CallerCheck,
        Decision,
        EmergencyMatch,
        LatencyTracker,
        SilenceAction,
        SilenceMonitor,
        TurnLatency,
        UtteranceDecision,
        check_caller,
        classify_answered_by,
        decide_utterance,
    )

Hook = Callable[..., Awaitable[None]]


# ===========================================================================
# Interface to the agent layer
# ===========================================================================


@dataclass
class AudioHooks:
    """Async callbacks the agent layer can register. All optional.

    Hooks run as their own tasks, so a slow hook never stalls audio. Keep them short
    anyway: they run during the call.
    """

    on_user_turn: Callable[[str], Awaitable[None]] | None = None  # final text of a user turn
    on_interrupt: Callable[[list[str]], Awaitable[None]] | None = None  # words played before cut-off
    on_emergency: Callable[[EmergencyMatch], Awaitable[None]] | None = None  # fires on the partial
    on_silence: Callable[[SilenceAction], Awaitable[None]] | None = None  # each prompt and the give-up
    on_voicemail: Callable[[CallerCheck], Awaitable[None]] | None = None  # voicemail or wrong person
    on_turn_metrics: Callable[[TurnLatency], Awaitable[None]] | None = None
    on_error: Callable[[str, str], Awaitable[None]] | None = None  # (service, message)
    on_call_end: Callable[[str], Awaitable[None]] | None = None  # reason


@dataclass
class AudioState:
    """Live state the agent may read at any time. Written only by the audio layer."""

    bot_speaking: bool = False
    user_turn_open: bool = False
    user_has_spoken: bool = False
    current_bot_words: list[str] = field(default_factory=list)  # being played now
    last_played_words: list[str] = field(default_factory=list)  # last bot turn, as heard
    last_bot_interrupted: bool = False
    emergency: EmergencyMatch | None = None  # first emergency heard; None = no emergency
    emergency_events: list[EmergencyMatch] = field(default_factory=list)
    caller_check: CallerCheck | None = None
    answered_by: str = "unknown"
    call_started_at: float = field(default_factory=time.monotonic)
    end_reason: str | None = None
    last_turn_latency: TurnLatency | None = None

    @property
    def emergency_flag(self) -> bool:
        return self.emergency is not None

    def seconds_since_start(self) -> float:
        return time.monotonic() - self.call_started_at


class _HookRunner:
    """Runs hooks as background tasks and keeps references so they aren't GC'd."""

    def __init__(self, log) -> None:
        self._log = log
        self._tasks: set[asyncio.Task] = set()

    def fire(self, hook: Hook | None, *args: Any) -> None:
        if hook is None:
            return
        try:
            task = asyncio.get_running_loop().create_task(self._run(hook, *args))
        except RuntimeError:  # no loop (unit tests of sync code)
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, hook: Hook, *args: Any) -> None:
        try:
            await hook(*args)
        except Exception:  # a broken hook must never break the call
            self._log.exception(f"[HOOK] {getattr(hook, '__name__', hook)} failed")

    async def drain(self, timeout: float = 2.0) -> None:
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=timeout)


# ===========================================================================
# Turn start: transcript based, backchannel and emergency aware (from bot.py)
# ===========================================================================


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


def decide(settings: AudioSettings, state: AudioState, frame: TranscriptionFrame | InterimTranscriptionFrame) -> UtteranceDecision:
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


# ===========================================================================
# Turn-safe STT (from bot.py)
# ===========================================================================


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


# ===========================================================================
# AudioGuard: emergency, voicemail / wrong person, silence bookkeeping
# ===========================================================================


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


# ===========================================================================
# Trace observer with latency metrics (from bot.py, plus metrics + played words)
# ===========================================================================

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
                    "cuts off the voice" if self._speaking
                    else "cancels the reply being prepared" if self._replying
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
                log.info(f"[MIC] 1 s of audio at {frame.sample_rate} Hz, loudest point {100 * self._mic_peak / 32768:.0f}%")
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


# ===========================================================================
# Session log (from bot.py)
# ===========================================================================


@contextmanager
def session_log(log_dir: Path, prefix: str = "call") -> Iterator[Any]:
    """Open one log file for one call, and close it when the call ends."""
    session = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = log_dir / f"{prefix}_{session}.log"
    sink = logger.add(
        path,
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | {message}",
        filter=lambda record: record["extra"].get("session") == session,  # keeps calls apart
        encoding="utf-8",
    )
    log = logger.bind(session=session)
    try:
        with logger.contextualize(session=session):
            log.info(f"Session started. Log file: {path}")
            yield log
    except Exception:
        log.exception("Bot crashed")
        raise
    finally:
        logger.remove(sink)


# ===========================================================================
# AudioProcessing: the layer
# ===========================================================================


class AudioProcessing:
    """The audio processing layer for one call.

    Create one per call with that call's :class:`AudioSettings`. It builds the Pipecat
    pieces (``build_*``), wires the events (``attach``), and exposes the agent
    interface (``state``, ``hooks``, ``say``, ``end_call``, ``on_amd_result``).
    """

    def __init__(
        self,
        settings: AudioSettings,
        *,
        hooks: AudioHooks | None = None,
        log=None,
        assemblyai_api_key: str | None = None,
        fallback_stt_factory: Callable[[AudioSettings], FrameProcessor] | None = None,
    ) -> None:
        """
        Args:
            settings: This call's settings (see ``AudioSettings.for_call``).
            hooks: Agent-layer callbacks.
            log: A loguru logger (e.g. from :func:`session_log`). Defaults to the global one.
            assemblyai_api_key: Defaults to ``ASSEMBLYAI_API_KEY``.
            fallback_stt_factory: Builds a backup STT service. When given, STT runs in a
                Pipecat ``ServiceSwitcher`` with failover. Note the backup must supply its
                own end-of-turn signal (see the doc's open questions).
        """
        self.settings = settings
        self.hooks = hooks or AudioHooks()
        self.log = log or logger
        self.state = AudioState()
        self.silence = SilenceMonitor(
            max_prompts=settings.max_silence_prompts,
            silence_is_emergency=settings.silence_is_emergency,
        )
        self.hooks_runner = _HookRunner(self.log)
        self._api_key = assemblyai_api_key or os.getenv("ASSEMBLYAI_API_KEY", "")
        self._fallback_stt_factory = fallback_stt_factory
        self._worker = None
        self._stt: FrameProcessor | None = None
        self._tts: FrameProcessor | None = None
        self._guard: AudioGuard | None = None
        self._ending = False
        self._max_duration_task: asyncio.Task | None = None
        self._caller_checked = False

    # ----- 8 kHz phone audio and sample rates -----

    def transport_params(self) -> dict[str, Callable[[], TransportParams]]:
        """Transport factories for ``pipecat.runner.utils.create_transport``.

        * ``webrtc``: browser test page (16 kHz in / 24 kHz out by default).
        * ``twilio``: Media Streams, 8 kHz mu-law. The runner builds the
          ``TwilioFrameSerializer`` (decode/encode mu-law, hang up on EndFrame) from
          ``TWILIO_ACCOUNT_SID`` / ``TWILIO_AUTH_TOKEN``.
        """
        from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams

        def webrtc() -> TransportParams:
            return TransportParams(audio_in_enabled=True, audio_out_enabled=True, audio_in_filter=self.build_noise_filter())

        def twilio() -> TransportParams:
            return FastAPIWebsocketParams(
                audio_in_enabled=True,
                audio_out_enabled=True,
                add_wav_header=False,
                audio_in_filter=self.build_noise_filter(),
            )

        return {"webrtc": webrtc, "twilio": twilio}

    def pipeline_params(self, **extra: Any) -> PipelineParams:
        """Pipeline params with this call's sample rates and metrics on.

        On Twilio both rates are 8000, so no resampling happens between the phone line,
        STT and TTS.
        """
        return PipelineParams(
            audio_in_sample_rate=self.settings.in_rate,
            audio_out_sample_rate=self.settings.out_rate,
            enable_metrics=True,
            enable_usage_metrics=True,
            **extra,
        )

    def worker_kwargs(self) -> dict[str, Any]:
        """Extra ``PipelineWorker`` kwargs for Langfuse tracing (one trace per call)."""
        return {
            "enable_tracing": True,
            "conversation_id": self.settings.call_id,
            "additional_span_attributes": self.trace_attributes(),
        }

    def trace_attributes(self) -> dict[str, Any]:
        """Labels for logs and traces. Internal ids only, never phone numbers."""
        return {
            "call_id": self.settings.call_id,
            "call_type": self.settings.call_purpose,
            "transport": self.settings.transport,
            "stt_provider": "assemblyai",
            "tts_provider": "assemblyai",
            "language": self.settings.language,
        }

    # ----- echo and noise -----

    def build_noise_filter(self):
        """Optional input noise filter. Echo itself is cancelled upstream (see doc)."""
        kind = self.settings.noise_filter
        if kind == "none":
            return None
        try:
            if kind == "rnnoise":
                from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter

                return RNNoiseFilter()
            if kind == "krisp":
                from pipecat.audio.filters.krisp_viva_filter import KrispVivaFilter

                return KrispVivaFilter()
        except Exception as e:  # missing optional dependency or licence
            self.log.warning(f"[AUDIO] noise filter {kind!r} unavailable ({e}); running without")
        return None

    # ----- STT with AssemblyAI end of turn and hesitant-speech tuning -----

    def build_stt(self) -> FrameProcessor:
        """AssemblyAI streaming STT with AssemblyAI's end-of-turn (not VAD silence).

        ``min_turn_silence`` and ``mode`` come from settings, so hesitant or stressed
        speakers get longer pauses before their turn is taken.
        """
        s = self.settings
        stt_settings: dict[str, Any] = {"model": s.stt_model, "mode": s.stt_mode}
        optional = {
            "min_turn_silence": s.min_turn_silence_ms,
            "max_turn_silence": s.max_turn_silence_ms,
            "end_of_turn_confidence_threshold": s.end_of_turn_confidence_threshold,
            "keyterms_prompt": list(s.keyterms) or None,
            "voice_focus": s.voice_focus,
        }
        stt_settings.update({k: v for k, v in optional.items() if v is not None})
        primary = TurnSafeSTT(
            api_key=self._api_key,
            sample_rate=s.in_rate,
            vad_force_turn_endpoint=False,  # AssemblyAI's turn detection: reads words, not just silence
            settings=AssemblyAISTTService.Settings(**stt_settings),
            reconnect_on_error=s.stt_reconnect_on_error,
            log=self.log,
        )
        self._register_error_handlers(primary, "stt")
        if self._fallback_stt_factory is None:
            self._stt = primary
            return primary
        from pipecat.pipeline.service_switcher import ServiceSwitcher, ServiceSwitcherStrategyFailover

        backup = self._fallback_stt_factory(s)
        self._register_error_handlers(backup, "stt_fallback")
        switcher = ServiceSwitcher(services=[primary, backup], strategy_type=ServiceSwitcherStrategyFailover)

        @switcher.strategy.event_handler("on_service_switched")
        async def _switched(strategy, service):
            self.log.warning(f"[STT] failed over to {service.name}")
            self.hooks_runner.fire(self.hooks.on_error, "stt", f"failed over to {service.name}")

        self._stt = switcher
        return switcher

    def build_tts(self) -> FrameProcessor:
        """AssemblyAI TTS at the pipeline's output rate (8000 on Twilio)."""
        s = self.settings
        tts = AssemblyAITTSService(
            api_key=self._api_key,
            sample_rate=s.out_rate,
            settings=AssemblyAITTSService.Settings(model=s.tts_model, voice=s.tts_voice, language=None),
        )
        self._register_error_handlers(tts, "tts")
        self._tts = tts
        return tts

    def build_turn_strategies(self) -> UserTurnStrategies:
        """Transcript-based start, AssemblyAI end of turn (bot.py)."""
        return UserTurnStrategies(
            start=[TranscriptTurnStartStrategy(self.settings, self.state, self.log)],
            stop=[ExternalUserTurnStopStrategy()],  # AssemblyAI decides when the user has finished
        )

    def user_aggregator_params(self) -> LLMUserAggregatorParams:
        """User aggregator params: turn strategies plus the silence timer.

        Pipecat's idle controller starts timing when the bot stops speaking and fires
        ``on_user_turn_idle`` after ``silence_prompt_after_s``. With
        ``user_idle_on_client_connected`` it also covers a caller who never speaks.
        """
        return LLMUserAggregatorParams(
            user_turn_strategies=self.build_turn_strategies(),
            user_idle_timeout=self.settings.silence_prompt_after_s,
            user_idle_on_client_connected=True,
            user_turn_stop_timeout=self.settings.user_turn_stop_timeout_s,
        )

    def input_processors(self) -> list[FrameProcessor]:
        """Processors between ``transport.input()`` and the user aggregator."""
        self._guard = AudioGuard(self)
        return [self._stt or self.build_stt(), self._guard]

    def output_processors(self) -> list[FrameProcessor]:
        """Processors between the LLM and ``transport.output()``."""
        return [self._tts or self.build_tts()]

    def observer(self, output: FrameProcessor) -> TraceObserver:
        """Trace + latency + played-words observer. Pass ``transport.output()``."""
        return TraceObserver(self, output)

    # ----- wiring -----

    def attach(self, *, worker, transport, user_aggregator, assistant_aggregator, context) -> None:
        """Register the event handlers that drive greeting, silence, turns and cleanup."""
        self._worker = worker
        self._context = context
        log = self.log

        @user_aggregator.event_handler("on_user_turn_stop_timeout")
        async def _stop_timeout(aggregator):
            log.info("[TURN] no stop signal arrived -> ended by the safety timeout")

        @user_aggregator.event_handler("on_user_turn_stopped")
        async def _turn_stopped(aggregator, strategy, message):
            text = getattr(message, "content", "") or ""
            log.info(f"[TURN] USER said: {text}")
            self.hooks_runner.fire(self.hooks.on_user_turn, text)

        @user_aggregator.event_handler("on_user_turn_idle")
        async def _idle(aggregator):
            await self.handle_silence()

        @assistant_aggregator.event_handler("on_assistant_turn_stopped")
        async def _assistant_stopped(aggregator, message):
            cut = " [interrupted]" if getattr(message, "interrupted", False) else ""
            log.info(f"[BOT] saved to conversation: {getattr(message, 'content', '') or '(nothing spoken)'}{cut}")

        @transport.event_handler("on_client_connected")
        async def _connected(transport, client):
            log.info(f"Client connected. Audio settings: {json.dumps(self.settings.summary())}")
            self.state.call_started_at = time.monotonic()
            self._start_max_duration_timer()
            await self.greet()

        @transport.event_handler("on_client_disconnected")
        async def _disconnected(transport, client):
            log.info("Client disconnected")
            await self.cleanup(reason=self.state.end_reason or "client_disconnected")
            await worker.cancel()

    def _register_error_handlers(self, service: FrameProcessor, label: str) -> None:
        if not hasattr(service, "event_handler"):
            return
        try:
            @service.event_handler("on_connection_error")
            async def _conn_error(svc, error):
                self.log.error(f"[{label.upper()}] connection error: {error}")
                self.hooks_runner.fire(self.hooks.on_error, label, str(error))
        except Exception:  # service without that event
            pass

    # ----- greeting on connect -----

    async def greet(self) -> None:
        """Greet the caller. Fixed text is fastest (no LLM round trip); LLM is more natural."""
        if self.settings.greeting_mode == "fixed":
            await self.say(self.settings.greeting_text)
        else:
            self._context.add_message({"role": "developer", "content": self.settings.greeting_instruction})
            await self._worker.queue_frames([LLMRunFrame()])

    async def say(self, text: str, *, append_to_context: bool = True) -> None:
        """Speak a fixed sentence (prompts, goodbyes). Goes into the context by default."""
        if self._worker is None:
            raise RuntimeError("attach() must be called first")
        await self._worker.queue_frames([TTSSpeakFrame(text, append_to_context=append_to_context)])

    # ----- emergency -----

    async def handle_emergency(self, match: EmergencyMatch) -> None:
        """Raise the emergency flag and tell the agent now, without waiting for end of turn."""
        first = self.state.emergency is None
        if first:
            self.state.emergency = match
        self.state.emergency_events.append(match)
        kind = "safe word" if match.via_safe_word else repr(match.phrase)
        stage = "final" if match.is_final else "partial"
        self.log.warning(f"[EMERGENCY] heard {kind} in {stage} transcript {match.text!r}{' (first)' if first else ''}")
        self.hooks_runner.fire(self.hooks.on_emergency, match)

    def clear_emergency(self) -> None:
        """Agent confirmed a false alarm (e.g. "help me with my route"). Keeps the history."""
        self.state.emergency = None

    # ----- silence -----

    async def handle_silence(self) -> None:
        """One idle timeout: say the next "are you there?" prompt, or give up."""
        if self._ending:
            return
        action = self.silence.on_idle()
        if action is None:
            return
        self.hooks_runner.fire(self.hooks.on_silence, action)
        if action.kind == "prompt":
            texts = self.settings.silence_prompt_texts
            text = texts[min(action.prompt_index, len(texts) - 1)]
            self.log.info(f"[SILENCE] quiet for {self.settings.silence_prompt_after_s:.0f} s -> prompt {action.prompt_index + 1}")
            await self.say(text)
        else:
            self.log.warning(f"[SILENCE] no response -> {action.outcome.value} ({action.reason})")
            await self.end_call(reason=f"no_response:{action.outcome.value}", goodbye=False)

    # ----- voicemail and wrong person -----

    def caller_check_pending(self) -> bool:
        return not self._caller_checked

    async def on_amd_result(self, answered_by: str | None) -> None:
        """Feed Twilio's AMD ``AnsweredBy`` (from the status callback) into the call."""
        verdict = classify_answered_by(answered_by)
        self.state.answered_by = verdict
        self.silence.on_amd(verdict)
        self.log.info(f"[AMD] AnsweredBy={answered_by!r} -> {verdict}")
        if verdict == "machine":
            await self.handle_caller_check(CallerCheck("voicemail", "amd", answered_by or "machine"))

    async def handle_caller_check(self, result: CallerCheck) -> None:
        """Voicemail or wrong person: tell the agent once, then end the call politely."""
        if self._caller_checked:
            return
        self._caller_checked = True
        self.state.caller_check = result
        self.log.warning(f"[CALLER] {result.verdict} detected from {result.source}: {result.detail!r}")
        self.hooks_runner.fire(self.hooks.on_voicemail, result)
        if result.verdict == "voicemail":
            # Never leave journey details on a voicemail.
            await self.end_call(reason="voicemail", goodbye=False)
        # Wrong person: the agent decides what to say (apologise, end), so no auto-hangup.

    # ----- graceful end of call -----

    def _start_max_duration_timer(self) -> None:
        async def _timer():
            await asyncio.sleep(self.settings.max_call_duration_s)
            self.log.warning("[CALL] max call duration reached")
            await self.end_call(reason="max_duration")

        try:
            self._max_duration_task = asyncio.get_running_loop().create_task(_timer())
        except RuntimeError:
            self._max_duration_task = None

    async def end_call(self, *, reason: str, goodbye: bool = True, text: str | None = None) -> None:
        """Say goodbye (optional), let queued audio finish, then end the pipeline.

        ``EndFrame`` flushes what is queued ahead of it; on Twilio the serializer then
        hangs up the call.
        """
        if self._ending:
            return
        self._ending = True
        self.state.end_reason = reason
        self.silence.end()
        self.log.info(f"[CALL] ending: {reason}")
        frames: list[Frame] = []
        if goodbye:
            frames.append(TTSSpeakFrame(text or self.settings.goodbye_text))
        frames.append(EndFrame())
        if self._worker is not None:
            await self._worker.queue_frames(frames)

    async def fail_call(self, message: str) -> None:
        """STT/TTS can't recover: apologise if TTS still works, then end."""
        self.log.error(f"[CALL] unrecoverable audio failure: {message}")
        await self.end_call(reason=f"audio_failure:{message}", text=self.settings.failure_text)

    # ----- cleanup on disconnect -----

    async def cleanup(self, *, reason: str) -> None:
        """Stop timers, let hooks finish, report the end. Safe to call twice."""
        if self._max_duration_task and not self._max_duration_task.done():
            self._max_duration_task.cancel()
        self.silence.end()
        if self.state.end_reason is None:
            self.state.end_reason = reason
        self.hooks_runner.fire(self.hooks.on_call_end, self.state.end_reason)
        await self.hooks_runner.drain()
        self.log.info(
            f"[CALL] cleaned up: reason={self.state.end_reason} emergency={self.state.emergency_flag} "
            f"silence_history={self.silence.history}"
        )
