"""Builds the Pipecat pieces for one call from its settings (a mixin of AudioProcessing)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pipecat.pipeline.worker import PipelineParams
from pipecat.processors.aggregators.llm_response_universal import LLMUserAggregatorParams
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.assemblyai.stt import AssemblyAISTTService
from pipecat.services.assemblyai.tts import AssemblyAITTSService
from pipecat.transports.base_transport import TransportParams
from pipecat.turns.user_stop import ExternalUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from audio.pipeline.guard import AudioGuard
from audio.pipeline.observer import TraceObserver
from audio.pipeline.stt import TurnSafeSTT
from audio.pipeline.turn import TranscriptTurnStartStrategy


class PipelineBuilders:
    def transport_params(self) -> dict[str, Callable[[], TransportParams]]:
        """Transport factories for ``pipecat.runner.utils.create_transport``.

        * ``webrtc``: browser test page (16 kHz in / 24 kHz out by default).
        * ``twilio``: Media Streams, 8 kHz mu-law. The runner builds the
          ``TwilioFrameSerializer`` (decode/encode mu-law, hang up on EndFrame) from
          ``TWILIO_ACCOUNT_SID`` / ``TWILIO_AUTH_TOKEN``.
        """
        from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams

        def webrtc() -> TransportParams:
            return TransportParams(
                audio_in_enabled=True, audio_out_enabled=True, audio_in_filter=self.build_noise_filter()
            )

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
