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

Verified against pipecat-ai 1.19.0."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Callable

from loguru import logger
from pipecat.processors.frame_processor import FrameProcessor

from audio.logic.silence import SilenceMonitor
from audio.pipeline.builders import PipelineBuilders
from audio.pipeline.control import CallControl
from audio.pipeline.guard import AudioGuard
from audio.pipeline.hooks import AudioHooks, HookRunner
from audio.pipeline.state import AudioState
from audio.settings.audio import AudioSettings


class AudioProcessing(PipelineBuilders, CallControl):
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
        self.hooks_runner = HookRunner(self.log)
        self._api_key = assemblyai_api_key or os.getenv("ASSEMBLYAI_API_KEY", "")
        self._fallback_stt_factory = fallback_stt_factory
        self._worker = None
        self._stt: FrameProcessor | None = None
        self._tts: FrameProcessor | None = None
        self._guard: AudioGuard | None = None
        self._ending = False
        self._max_duration_task: asyncio.Task | None = None
        self._caller_checked = False
        self._hold_task: asyncio.Task | None = None

    def attach(self, *, worker, transport, user_aggregator, assistant_aggregator, context) -> None:
        """Register the event handlers that drive greeting, silence, turns and cleanup."""
        self._worker = worker
        self._context = context
        log = self.log

        @user_aggregator.event_handler("on_user_turn_stop_timeout")
        async def _stop_timeout(aggregator):
            log.info("[TURN] no stop signal arrived -> ended by the safety timeout")

        @user_aggregator.event_handler("on_user_turn_started")
        async def _turn_started(aggregator, *args):
            self.resume_silence()  # at the start, so it can't undo a hold the agent asks for in reply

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

        @worker.event_handler("on_pipeline_error")
        async def _pipeline_error(worker, frame):
            # With a fallback, self._stt is the switcher: one dead service inside it is not the end.
            if frame.processor in (self._stt, self._tts) and not frame.processor.is_usable:
                await self.fail_call(frame.processor.name)

        @transport.event_handler("on_client_connected")
        async def _connected(transport, client):
            log.info(f"Client connected. Audio settings: {json.dumps(self.settings.summary())}")
            self.state.call_started_at = time.monotonic()
            self._start_max_duration_timer()
            await self.greet()
            self.hooks_runner.fire(self.hooks.on_call_start)

        @transport.event_handler("on_client_disconnected")
        async def _disconnected(transport, client):
            log.info("Client disconnected")
            await self.cleanup(reason=self.state.end_reason or "client_disconnected")
            await worker.cancel()
