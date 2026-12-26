"""Audio and agent as one call: same call-context, same id, shared silence and failure handling."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pytest.importorskip("pipecat")
pytest.importorskip("langgraph")

from pipecat.frames.frames import EndFrame, ErrorFrame  # noqa: E402
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.processors.frame_processor import FrameProcessor  # noqa: E402
from pipecat.transports.base_transport import BaseTransport  # noqa: E402

from audio.logic.emergency import EmergencyMatch  # noqa: E402
from call import CheckInCall, ContactCall  # noqa: E402
from dummy import SCENARIOS  # noqa: E402

SCENARIO = SCENARIOS["contactAlert"]


class FakeTransport(BaseTransport):
    def __init__(self):
        super().__init__()
        self.ends = FrameProcessor(name="in"), FrameProcessor(name="out")
        self._register_event_handler("on_client_connected")
        self._register_event_handler("on_client_disconnected")

    def input(self):
        return self.ends[0]

    def output(self):
        return self.ends[1]


def make(monkeypatch, **kwargs):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", "x")
    return ContactCall(SCENARIO["callContext"], callId="CA1", escalation=SCENARIO["extras"], **kwargs)


def testBothLayersShareOneCallIdAndOneContext(monkeypatch):
    call = make(monkeypatch)
    assert call.audio.settings.call_id == "CA1"
    assert call.brain.config["configurable"]["thread_id"] == "CA1"
    assert call.audio.settings.call_purpose == "contact_alert"
    assert {call.facts.contactName, call.facts.travellerName} <= set(call.audio.settings.keyterms)


def testPhoneCallsRunAtEightKilohertz(monkeypatch):
    assert make(monkeypatch, transport="twilio").audio.settings.in_rate == 8000


def testSilenceReachesTheAgentAndAnyOtherListener(monkeypatch):
    async def go():
        seen, call = [], make(monkeypatch)

        async def listener(action):
            seen.append(action.kind)

        call.audio.hooks.on_silence = listener
        worker = call.build(FakeTransport())
        queued = []

        async def queue_frame(frame):
            queued.append(frame.event["kind"])

        monkeypatch.setattr(worker, "queue_frame", queue_frame)
        await call.audio.hooks.on_silence(SimpleNamespace(kind="prompt"))
        return seen, queued

    assert asyncio.run(go()) == (["prompt"], ["silence"])


@pytest.mark.parametrize("service, permanent, ends", [("tts", True, True), ("stt", True, True), ("tts", False, False)])
def testOnlyADeadVoiceProviderEndsTheCallAsFailed(monkeypatch, service, permanent, ends):
    async def go():
        call = make(monkeypatch)
        worker = call.build(FakeTransport())
        queued = []

        async def queue_frames(frames):
            queued.extend(frames)

        monkeypatch.setattr(worker, "queue_frames", queue_frames)
        processor = {"tts": call.audio._tts, "stt": call.audio._stt}[service]
        await processor.push_error("gone", force_treat_as_permanent=permanent)
        await worker._call_event_handler("on_pipeline_error", ErrorFrame(error="gone", processor=processor))
        await asyncio.sleep(0.05)
        return call, queued

    call, queued = asyncio.run(go())
    assert any(isinstance(f, EndFrame) for f in queued) is ends
    assert (call.audio.state.end_reason or "").startswith("audio_failure") is ends


def makeCheckIn(monkeypatch, context=None, **kwargs):
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", "x")
    return CheckInCall(context or SCENARIOS["checkin"]["callContext"], callId="CA2", transport="twilio", **kwargs)


def testDangerWordsReachTheCheckInAgentEvenIfTheCallDropsAtOnce(monkeypatch):
    async def go():
        effects = []

        async def onEffect(effect):
            effects.append(effect)

        call = makeCheckIn(monkeypatch, onEffect=onEffect)
        call.build(FakeTransport())
        assert call.brain.turnEvent(LLMContext())["emergency"] is False
        await call.audio.handle_emergency(EmergencyMatch("help me", "help me", is_final=False))
        assert call.brain.turnEvent(LLMContext())["emergency"] is True
        await call.brain.cleanup()
        return effects

    [effect] = asyncio.run(go())
    assert (effect["kind"], effect["data"]["result"]) == ("checkin_result", "help_requested")


@pytest.mark.parametrize("status, resolution", [("active", None), ("cancelled", "cancelled")])
def testAnEarlierSafeAnswerDoesNotCloseThisCheckIn(monkeypatch, status, resolution):
    context = {**SCENARIOS["checkin"]["callContext"], "status": status}
    context["checkins"] = [{**context["checkins"][0], "status": "no_answer"}, context["checkins"][1]]
    context["last_confirmed_checkin_at"] = "2026-12-21T16:20:00+00:00"  # after the missed one
    assert makeCheckIn(monkeypatch, context).facts.resolution == resolution


def testTheCheckInNeedsNoOpenAiKey(monkeypatch):
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", "x")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    CheckInCall(SCENARIOS["checkin"]["callContext"], callId="CA3")
