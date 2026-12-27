"""What happens during a call: greet, speak, emergency, silence, voicemail, end (a mixin of AudioProcessing)."""

from __future__ import annotations

import asyncio

from pipecat.frames.frames import (
    EndFrame,
    Frame,
    LLMRunFrame,
    TTSSpeakFrame,
)

from audio.logic.caller import CallerCheck, classify_answered_by
from audio.logic.emergency import EmergencyMatch


class CallControl:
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

    async def handle_silence(self) -> None:
        """One idle timeout: say the next "are you there?" prompt, or give up."""
        if self._ending or self._hold_task:
            return
        action = self.silence.on_idle()
        if action is None:
            return
        self.hooks_runner.fire(self.hooks.on_silence, action)
        if action.kind == "prompt":
            texts = self.settings.silence_prompt_texts
            text = texts[min(action.prompt_index, len(texts) - 1)]
            self.log.info(
                f"[SILENCE] quiet for {self.settings.silence_prompt_after_s:.0f} s -> prompt {action.prompt_index + 1}"
            )
            await self.say(text)
        else:
            self.log.warning(f"[SILENCE] no response -> {action.outcome.value} ({action.reason})")
            await self.end_call(reason=f"no_response:{action.outcome.value}", goodbye=False)

    def pause_silence(self, seconds: float) -> None:
        """The caller asked us to hold: no prompts until then, or until they speak."""
        self.resume_silence()

        async def _hold():
            await asyncio.sleep(seconds)
            self._hold_task = None
            if not (self.state.user_turn_open or self.state.bot_speaking):  # else the idle timer takes over again
                await self.handle_silence()

        self._hold_task = asyncio.get_running_loop().create_task(_hold())

    def resume_silence(self) -> None:
        if self._hold_task:
            self._hold_task.cancel()
            self._hold_task = None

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

    async def cleanup(self, *, reason: str) -> None:
        """Stop timers, let hooks finish, report the end. Safe to call twice."""
        if self._max_duration_task and not self._max_duration_task.done():
            self._max_duration_task.cancel()
        self.resume_silence()
        self.silence.end()
        if self.state.end_reason is None:
            self.state.end_reason = reason
        self.hooks_runner.fire(self.hooks.on_call_end, self.state.end_reason)
        await self.hooks_runner.drain()
        self.log.info(
            f"[CALL] cleaned up: reason={self.state.end_reason} emergency={self.state.emergency_flag} "
            f"silence_history={self.silence.history}"
        )
