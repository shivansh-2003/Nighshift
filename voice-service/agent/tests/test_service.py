"""LangGraphLLMService with real Pipecat frames, a fake model and no network."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("pipecat")

from pipecat.frames.frames import (  # noqa: E402
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TTSSpeakFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.tests.utils import SleepFrame, run_test  # noqa: E402

from agent.facts import buildIncidentFacts  # noqa: E402
from agent.frames import AgentEventFrame  # noqa: E402
from agent.service import LangGraphLLMService, defaultModel  # noqa: E402
from agent.tests.test_facts_scripts import NOW, context  # noqa: E402
from agent.tests.test_graph import CONFIRM, FakeModel  # noqa: E402
from agent.writeback import EventWriter  # noqa: E402
from audio.pipeline.layer import AudioProcessing  # noqa: E402
from audio.settings import AudioSettings  # noqa: E402

ASKED = "Am I speaking with Priya?"


class FakeWorker:
    def __init__(self):
        self.frames = []

    async def queue_frames(self, frames):
        self.frames.extend(frames)

    async def queue_frame(self, frame):
        self.frames.append(frame)


def make(*turns, onEffect=None, model=None):
    audio = AudioProcessing(AudioSettings.for_call({"call_purpose": "contact_alert"}), assemblyai_api_key="x")
    worker = audio._worker = FakeWorker()
    brain = LangGraphLLMService(
        facts=buildIncidentFacts(context()),
        audio=audio,
        model=model or FakeModel(turns),
        onEffect=onEffect,
        clock=lambda: NOW,
    )
    brain.attach(worker)
    return brain, audio, worker


def turnFrame(*messages, speculation=False):
    roles = {"u": "user", "a": "assistant"}
    return LLMContextFrame(
        LLMContext([{"role": roles[who], "content": text} for who, text in messages]), speculation=speculation
    )


def text(frames):
    return "".join(f.text for f in frames if isinstance(f, (LLMTextFrame, TTSSpeakFrame)))


def send(brain, *frames):
    return asyncio.run(run_test(brain, frames_to_send=[*frames, SleepFrame(0.1)]))[0]


def testUserTurnStreamsOneResponse():
    brain, _, _ = make(CONFIRM)
    down = send(brain, turnFrame(("a", ASKED), ("u", "yes")))
    kinds = [type(f) for f in down if isinstance(f, (LLMFullResponseStartFrame, LLMTextFrame, LLMFullResponseEndFrame))]
    assert kinds[0] is LLMFullResponseStartFrame and kinds[-1] is LLMFullResponseEndFrame
    assert kinds.count(LLMFullResponseStartFrame) == 1 and "hasn't answered" in text(down)


def testSpeculativeFrameRunsNothing():
    brain, _, _ = make()
    assert text(send(brain, turnFrame(("u", "yes"), speculation=True))) == ""


def testHeardIsOnlyWhatFollowedTheLastUserTurn():
    brain, _, _ = make()
    frame = turnFrame(("a", "one"), ("u", "x"), ("a", "two"), ("a", "three"), ("u", "y"))
    assert brain.turnEvent(frame.context)["heard"] == "two three"


def testInterruptedReplyIsMarkedForTheModel():
    brain, audio, _ = make()
    audio.state.last_bot_interrupted = True
    event = brain.turnEvent(turnFrame(("a", "one two"), ("u", "wait")).context)
    assert event["history"][0]["content"] == "one two [interrupted]" and event["heard"] == "one two"


def testLastWordsCannotBeTalkedOverAndHangUpFollows():
    brain, audio, worker = make(("mark_failed", {"reason": "declined"}))
    down = send(brain, turnFrame(("a", ASKED), ("u", "stop calling me")))
    last = [f for f in down if isinstance(f, TTSSpeakFrame)]
    assert len(last) == 1 and last[0].interruptible is False and "Goodbye" in last[0].text
    assert audio.state.end_reason == "declined" and type(worker.frames[-1]).__name__ == "EndFrame"


def testInterruptionCancelsTheModelAndTheNextTurnWorks():
    class Slow(FakeModel):
        async def astream(self, messages):
            if not self.prompts:
                self.prompts.append(messages)
                await asyncio.sleep(5)
            async for chunk in super().astream(messages):
                yield chunk

    brain, _, _ = make(model=Slow([CONFIRM]))
    down = send(
        brain,
        turnFrame(("a", ASKED), ("u", "hmm well")),
        SleepFrame(0.1),
        InterruptionFrame(),
        SleepFrame(0.1),
        turnFrame(("a", ASKED), ("u", "hmm well"), ("u", "yes speaking")),
    )
    assert "hasn't answered" in text(down)


def testHooksQueueEventsInOrderWithSpeech():
    async def go():
        brain, audio, worker = make()
        await audio.hooks.on_call_start()
        await audio.hooks.on_silence(SimpleNamespace(kind="prompt"))
        await audio.hooks.on_silence(SimpleNamespace(kind="give_up"))
        return worker.frames

    frames = asyncio.run(go())
    assert [f.event["kind"] for f in frames] == ["call_started", "silence"]
    assert all(isinstance(f, AgentEventFrame) and not f.interruptible for f in frames)


def testCallStartedAsksForTheContact():
    brain, _, _ = make()
    assert text(send(brain, AgentEventFrame({"kind": "call_started"}))).strip() == ASKED


def testHoldPausesSilencePrompts():
    brain, audio, _ = make(("hold", {"seconds": 20}))
    held = []
    audio.pause_silence = held.append
    send(brain, turnFrame(("a", ASKED), ("u", "one second")))
    assert held == [20]


def testResultIsReportedOnceWhenThePipelineEnds():
    got = []

    async def onEffect(effect):
        got.append(effect)

    brain, audio, _ = make(CONFIRM, onEffect=onEffect)
    audio.state.last_played_words = []
    send(brain, turnFrame(("a", ASKED), ("u", "yes")))
    assert [e["kind"] for e in got] == ["contact_confirmed", "contact_called"]
    assert got[-1]["data"]["result"] == "hung_up_before_briefing"


def testFailedEffectDoesNotBreakTheCall():
    async def onEffect(effect):
        raise RuntimeError("web app is down")

    brain, _, _ = make(CONFIRM, onEffect=onEffect)
    assert "hasn't answered" in text(send(brain, turnFrame(("a", ASKED), ("u", "yes"))))


def testGraphCrashIsNeverSilent():
    brain, _, _ = make()

    class Broken:
        def astream(self, *args, **kwargs):
            raise RuntimeError("boom")

    brain.graph = Broken()
    assert "say it again" in text(send(brain, turnFrame(("u", "hello"))))


def testSafeNewsCutsInWhileTheBotIsTalking():
    brain, audio, _ = make()
    audio.state.bot_speaking = True
    brain.facts = buildIncidentFacts(context(status="completed"))
    down = send(brain, AgentEventFrame({"kind": "journey_update"}))
    kinds = [type(f) for f in down]
    assert kinds.index(InterruptionFrame) < kinds.index(TTSSpeakFrame)


def testConversationsAreNotStoredByTheProvider(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert defaultModel().store is False  # also saves about a second per turn


# ----- write-back -----


def testEventIsPostedInTheInternalApiShapeAndRetried():
    seen = []

    def server(request):
        seen.append(request)
        return httpx.Response([503, 409, 201][len(seen) - 1])

    writer = EventWriter(
        "http://web/internal/v1", "token", "call-1", "journey-1", transport=httpx.MockTransport(server), wait=0
    )
    effect = {"kind": "contact_called", "summary": "Called Priya Sharma: committed.", "data": {"result": "committed"}}
    asyncio.run(writer(effect))
    assert len(seen) == 3 and seen[0].url.path == "/internal/v1/journeys/journey-1/events"
    assert {r.headers["Idempotency-Key"] for r in seen} == {"call-1:contact_called"}
    assert seen[0].headers["Authorization"] == "Bearer token"
    assert json.loads(seen[0].content) == {**effect, "provenance": "system_generated"}
