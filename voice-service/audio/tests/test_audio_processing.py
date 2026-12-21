"""Glue tests for AudioProcessing: builds real Pipecat objects (no network) and a fake worker."""

import asyncio

import pytest

pytest.importorskip("pipecat")

from pipecat.frames.frames import EndFrame, TTSSpeakFrame  # noqa: E402

from audio.logic.caller import CallerCheck
from audio.logic.silence import SilenceOutcome
from audio.pipeline.hooks import AudioHooks  # noqa: E402
from audio.pipeline.layer import AudioProcessing  # noqa: E402
from audio.pipeline.turn import TranscriptTurnStartStrategy  # noqa: E402
from audio.settings.audio import AudioSettings


class FakeWorker:
    def __init__(self):
        self.frames = []

    async def queue_frames(self, frames):
        self.frames.extend(frames)


def make(purpose="checkin", **hooks):
    audio = AudioProcessing(
        AudioSettings.for_call({"call_type": purpose}), hooks=AudioHooks(**hooks), assemblyai_api_key="x"
    )
    audio._worker = FakeWorker()
    return audio


def test_builds_pipecat_pieces_with_8khz():
    audio = make()
    stt = audio.build_stt()
    tts = audio.build_tts()
    params = audio.pipeline_params()
    assert (params.audio_in_sample_rate, params.audio_out_sample_rate) == (8000, 8000)
    assert stt._settings.min_turn_silence == 300 and stt._settings.mode == "balanced"
    assert tts is not None
    agg = audio.user_aggregator_params()
    assert agg.user_idle_timeout == 8.0
    assert isinstance(agg.user_turn_strategies.start[0], TranscriptTurnStartStrategy)
    assert set(audio.transport_params()) == {"webrtc", "twilio"}


def test_silence_flow_prompts_then_ends():
    seen = []

    async def on_silence(action):
        seen.append(action)

    async def run():
        audio = make(on_silence=on_silence)
        for _ in range(3):
            await audio.handle_silence()
        await audio.hooks_runner.drain()
        return audio

    audio = asyncio.run(run())
    texts = [f.text for f in audio._worker.frames if isinstance(f, TTSSpeakFrame)]
    assert texts == list(audio.settings.silence_prompt_texts)
    assert isinstance(audio._worker.frames[-1], EndFrame)
    assert seen[-1].outcome == SilenceOutcome.MISSED_CALL
    assert audio.state.end_reason == "no_response:missed_call"


def test_voicemail_from_amd_ends_without_speaking():
    got = []

    async def on_voicemail(r):
        got.append(r)

    async def run():
        audio = make(on_voicemail=on_voicemail)
        await audio.on_amd_result("machine_end_beep")
        await audio.handle_caller_check(CallerCheck("voicemail", "transcript", "again"))  # ignored, once only
        await audio.hooks_runner.drain()
        return audio

    audio = asyncio.run(run())
    assert [type(f) for f in audio._worker.frames] == [EndFrame]
    assert len(got) == 1 and got[0].source == "amd"


def test_emergency_sets_flag_and_fires_hook():
    from audio.logic.emergency import EmergencyMatch

    got = []

    async def on_emergency(m):
        got.append(m)

    async def run():
        audio = make("sos", on_emergency=on_emergency)
        await audio.handle_emergency(EmergencyMatch("help", "help", is_final=False))
        await audio.hooks_runner.drain()
        return audio

    audio = asyncio.run(run())
    assert audio.state.emergency_flag and got[0].phrase == "help"
    audio.clear_emergency()
    assert not audio.state.emergency_flag and len(audio.state.emergency_events) == 1


def test_end_call_is_idempotent():
    async def run():
        audio = make()
        await audio.end_call(reason="done")
        await audio.end_call(reason="again")
        return audio

    audio = asyncio.run(run())
    assert [type(f) for f in audio._worker.frames] == [TTSSpeakFrame, EndFrame]
    assert audio.state.end_reason == "done"


# ---- frames through real Pipecat processors --------------------------------------------

from pipecat.frames.frames import (  # noqa: E402
    BotStartedSpeakingFrame,
    InterimTranscriptionFrame,
    InterruptionFrame,
    TranscriptionFrame,
    UserStartedSpeakingFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair  # noqa: E402
from pipecat.tests.utils import SleepFrame, run_test  # noqa: E402

from audio.pipeline.guard import AudioGuard  # noqa: E402


def interim(text):
    return InterimTranscriptionFrame(text=text, user_id="u", timestamp="t")


def test_guard_raises_emergency_on_partial_while_bot_talks():
    got = []

    async def on_emergency(m):
        got.append(m)

    async def run():
        audio = make("checkin", on_emergency=on_emergency)
        down, up = await run_test(
            AudioGuard(audio),
            frames_to_send=[BotStartedSpeakingFrame(), interim("okay help"), interim("okay help"), SleepFrame(0.1)],
        )
        await audio.hooks_runner.drain()
        return audio, down, up

    audio, down, up = asyncio.run(run())
    assert audio.state.emergency_flag and audio.state.emergency.phrase == "help"
    assert len(got) == 1  # repeated partial reported once
    assert any(isinstance(f, InterruptionFrame) for f in list(down) + list(up))


def _user_agg(audio):
    user, _ = LLMContextAggregatorPair(LLMContext(), user_params=audio.user_aggregator_params())
    return user


def test_backchannel_does_not_start_turn_but_wait_does():
    async def run(text):
        audio = make("checkin")
        audio.state.bot_speaking = True  # AudioGuard/observer set this in a real call
        down, _ = await run_test(_user_agg(audio), frames_to_send=[interim(text), SleepFrame(0.2)])
        return down

    assert not any(isinstance(f, UserStartedSpeakingFrame) for f in asyncio.run(run("uh-huh")))
    assert any(isinstance(f, UserStartedSpeakingFrame) for f in asyncio.run(run("wait")))


def test_wrong_person_from_final_transcript():
    got = []

    async def on_voicemail(r):
        got.append(r)

    async def run():
        audio = make("checkin", on_voicemail=on_voicemail)
        await run_test(
            AudioGuard(audio),
            frames_to_send=[
                TranscriptionFrame(text="sorry, wrong number", user_id="u", timestamp="t"),
                SleepFrame(0.1),
            ],
        )
        await audio.hooks_runner.drain()
        return audio

    audio = asyncio.run(run())
    assert got and got[0].verdict == "wrong_person"
    assert audio.state.user_has_spoken


# ---- what the agent layer needs ---------------------------------------------------------


def test_pause_silence_holds_prompts_then_asks():
    async def run():
        audio = make("contact_alert")
        audio.pause_silence(0.05)
        await audio.handle_silence()
        during = len(audio._worker.frames)
        await asyncio.sleep(0.1)
        return during, audio

    during, audio = asyncio.run(run())
    assert during == 0
    assert [f.text for f in audio._worker.frames] == ["Are you there?"]


def test_user_turn_ends_the_pause():
    async def run():
        audio = make("contact_alert")
        audio.pause_silence(0.05)
        audio.resume_silence()
        await asyncio.sleep(0.1)
        return audio

    assert asyncio.run(run())._worker.frames == []


def test_hold_expiring_mid_sentence_does_not_talk_over_the_caller():
    async def run():
        audio = make("contact_alert")
        audio.state.user_turn_open = True
        audio.pause_silence(0.02)
        await asyncio.sleep(0.06)
        return audio

    assert asyncio.run(run())._worker.frames == []
