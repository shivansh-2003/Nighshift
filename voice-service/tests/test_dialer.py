"""The dialer against a fake web app and Twilio: one call per dial, nobody forgotten, whatever crashes.

Uses fakeredis; set TEST_REDIS_URL to a scratch Redis (it is flushed) to run against a real one.
"""

import asyncio
import json
import os
import sys
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for module in ("pipecat", "twilio", "langgraph", "fakeredis"):
    pytest.importorskip(module)

import fakeredis  # noqa: E402
import redis.asyncio  # noqa: E402
from twilio.base.exceptions import TwilioRestException  # noqa: E402
from twilio.request_validator import RequestValidator  # noqa: E402

import dialer.place  # noqa: E402
import dialer.stream  # noqa: E402
import server  # noqa: E402
from dialer.api import NightShiftApi  # noqa: E402
from dialer.consumer import CHECKINS, SOS  # noqa: E402
from dialer.escalate import CALL_GAP_S, CALLS  # noqa: E402
from dialer.results import checkInOutcome, contactResult  # noqa: E402
from dialer.store import DIALS, ESCALATIONS, LIVE, LONGEST_CALL_S, RECHECK_S  # noqa: E402
from tests.fakes import CHECK_IN, CONTACT, JOURNEY, TRAVELLER, FakeTwilio, FakeWeb  # noqa: E402

HOST = "voice.example.com"
ENV = {
    "VOICE_PUBLIC_URL": f"https://{HOST}",
    "TWILIO_AUTH_TOKEN": "secret",
    "TWILIO_FROM_NUMBER": "+12025550000",
    "DIAL_ALLOWLIST": f"{TRAVELLER}, {CONTACT}",
}
DIAL = f"ci:{CHECK_IN}:0"


def refusal(status, code=0):
    return TwilioRestException(status, "/Calls", "no", code)


class World:
    """One voice service with its fakes, and shortcuts for what the outside world does to it."""

    def __init__(self, redisClient, clock, web, **env):
        self.redis, self.clock, self.web, self.twilio = redisClient, clock, web, FakeTwilio()
        self.env = {**ENV, **env}
        self.service = self.another()

    def another(self):
        """A second worker, or this one after a restart: same Redis, web app and Twilio, empty memory."""
        api = NightShiftApi("http://web/internal/v1", "t", transport=httpx.MockTransport(self.web.handle), wait=0)
        return server.VoiceService(self.env, self.redis, self.twilio, api)

    async def event(self, stream, kind, eventId=None, **fields):
        eventId = eventId or kind  # the same event delivered twice keeps its id
        await self.redis.xadd(stream, {"event_id": eventId, "type": kind, "journey_id": JOURNEY, **fields})

    async def due(self):
        await self.event(CHECKINS, "checkin.due", check_in_id=CHECK_IN)

    async def consume(self, service=None):
        for consumer in (service or self.service).consumers:
            await consumer.prepare()
            await consumer.once(block=None)

    async def post(self, path, form, signedWith="secret"):
        url = f"https://{HOST}{path}"
        headers = {"X-Twilio-Signature": RequestValidator(signedWith).compute_signature(url, form)}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(self.service.app), base_url="http://inner") as http:
            return (await http.post(path, data=form, headers=headers)).status_code

    async def status(self, call, status, **extra):
        call.status = status
        return await self.post(f"/twilio/status/{call.dialId}", {"CallSid": call.sid, "CallStatus": status, **extra})

    async def talk(self, call, result):
        """The conversation opened, and the agent reached this result."""
        await self.service.store.advance(call.dialId, "streaming", streamed="1")
        if result:
            await self.service.store.note(call.dialId, agent_result=result)

    async def later(self, seconds):
        self.clock[0] += seconds
        await self.service.catchUp()


@pytest.fixture
def play(monkeypatch):
    """play(scenario, **web) runs `async def scenario(world)`."""
    clock, real = [0.0], time.time
    monkeypatch.setattr(time, "time", lambda: real() + clock[0])
    monkeypatch.setattr(dialer.place, "BACKOFF_S", (0.001, 0.001))

    def run(scenario, env=None, **web):
        async def go():
            url = os.getenv("TEST_REDIS_URL")
            client = (
                redis.asyncio.Redis.from_url(url, decode_responses=True)
                if url
                else fakeredis.FakeAsyncRedis(decode_responses=True)
            )
            await client.flushdb()
            try:
                await scenario(World(client, clock, FakeWeb(**web), **(env or {})))
            finally:
                await client.aclose()

        asyncio.run(go())

    return run


# ----- results -----


@pytest.mark.parametrize(
    "dial, checkIn, contact",
    [
        ({"agent_result": "confirmed_safe", "answered_by": "machine_start"}, "confirmed_safe", "confirmed_safe"),
        ({"twilio_status": "no-answer"}, "no_answer", "no_answer"),
        ({"twilio_status": "busy"}, "no_answer", "no_answer"),
        ({"twilio_status": "completed", "streamed": "1", "answered_by": "machine_end_beep"}, "no_answer", "voicemail"),
        ({"twilio_status": "completed", "answered_by": "fax"}, "no_answer", "voicemail"),
        ({"twilio_status": "failed", "sip_code": "404"}, "unreachable", "failed"),
        ({"twilio_status": "failed", "sip_code": "503"}, "failed", "failed"),
        ({"twilio_status": "completed"}, "failed", "failed"),
        ({"twilio_status": "completed", "streamed": "1"}, "uncertain", "failed"),
        ({"twilio_status": "canceled"}, "failed", "failed"),
    ],
)
def testEveryWayACallCanEnd(dial, checkIn, contact):
    assert (checkInOutcome(dial), contactResult(dial)) == (checkIn, contact)


# ----- placing -----


def testACheckInIsCalledAndItsOutcomeStored(play):
    async def scenario(world):
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        assert (call.to, call.dialId) == (TRAVELLER, DIAL) and world.web.names() == ["claim", "started"]
        for status in ("ringing", "in-progress"):
            assert await world.status(call, status) == 204
        await world.talk(call, "confirmed_safe")
        await world.status(call, "completed")
        assert world.web.checkIn == "confirmed_safe" and world.web.journey == "active"
        assert await world.redis.zcard(DIALS) == await world.redis.zcard(LIVE) == 0

    play(scenario)


def testTwoWorkersWithTheSameEventPlaceOneCall(play):
    async def scenario(world):
        other = world.another()
        event = {"event_id": "e1", "type": "checkin.due", "journey_id": JOURNEY, "check_in_id": CHECK_IN}
        await asyncio.gather(*(s.consumers[0].handle(event) for s in (world.service, other)))
        assert len(world.twilio.placed) == 1

    play(scenario)


def testALostReplyIsLookedUpNotRedialled(play):
    async def scenario(world):
        world.twilio.after.append(ConnectionError("reply lost"))
        await world.due()
        await world.consume()
        assert world.web.names() == ["claim"]
        await world.later(RECHECK_S + 1)
        assert len(world.twilio.placed) == 1 and world.web.names() == ["claim", "started"]

    play(scenario)


def testACallThatNeverRangIsPlacedAgainOnce(play):
    async def scenario(world):
        world.twilio.before.append(refusal(503))
        await world.due()
        await world.consume()
        await world.later(RECHECK_S + 1)
        assert world.twilio.placed == []
        world.web.checkIn = "pending"  # the web app's lease ran out
        await world.service.checkIns.sweep()
        await world.service.checkIns.sweep()
        assert len(world.twilio.placed) == 1

    play(scenario)


def testTheSameDialIsNeverPlacedTwiceEvenWhenThePersonIsFree(play):
    async def scenario(world):
        fields = {"purpose": "checkin", "journey_id": JOURNEY, "check_in_id": CHECK_IN, "attempt": "0"}
        for attempt in range(2):
            assert await world.service.dialer.place(DIAL, TRAVELLER, person=JOURNEY, **fields) == "CA1"
            await world.redis.delete(LIVE)
        assert len(world.twilio.placed) == 1

    play(scenario)


def testAContactOnAnAlertCallIsNotRungForASecondReasonUntilItEnds(play):
    async def scenario(world):
        await world.event(SOS, "sos.requested")
        await world.consume()
        await world.service.escalation.decide(JOURNEY, "missed_checkins")
        await world.service.escalation.notify(JOURNEY, "missed_checkins")
        [first] = world.twilio.to(CONTACT)
        await world.talk(first, "committed")
        await world.status(first, "completed")
        await world.later(RECHECK_S + 1)
        assert [c.dialId.split(":")[3] for c in world.twilio.to(CONTACT)] == ["sos", "missed_checkins"]

    play(scenario)


@pytest.mark.parametrize("age, owner", [(3600, None), (0, "ci:other:0")])
def testAnotherCallToTheSameNumberIsNotMistakenForALostOne(play, age, owner):
    async def scenario(world):
        world.twilio.after.append(ConnectionError())
        with pytest.raises(ConnectionError):
            world.twilio.calls.create(to=TRAVELLER, twiml='value="ci:other:0" value="t"')
        world.twilio.placed[0].date_created -= timedelta(seconds=age)
        if owner:
            await world.redis.set("call:CA1", owner)
        world.twilio.before.append(refusal(503))
        await world.due()
        await world.consume()
        await world.later(RECHECK_S + 1)
        assert "started" not in world.web.names() and not await world.service.store.get(DIAL)

    play(scenario)


def testTooManyRequestsIsRetriedAndARefusalIsReported(play):
    async def scenario(world):
        world.twilio.before += [refusal(429), refusal(400, 21215)]
        await world.due()
        await world.consume()
        await world.later(1)
        assert world.twilio.placed == [] and world.web.checkIn == "failed"

    play(scenario, retries=0, consent="declined")


def testANumberNotOnTheListIsNeverRungOrTexted(play):
    async def scenario(world):
        await world.due()
        await world.consume()
        await world.later(1)
        assert world.twilio.placed == world.twilio.texts == [] and world.web.checkIn == "failed"

    play(scenario, env={"DIAL_ALLOWLIST": ""})


@pytest.mark.parametrize(
    "env, allowed",
    [({}, frozenset()), ({"APP_ENV": "production"}, None), ({"DIAL_ALLOWLIST": "+1 202 555 0100"}, {TRAVELLER})],
)
def testOnlyProductionMayCallAnyone(env, allowed):
    assert server.allowedNumbers(env) == allowed


def testCheckInsWaitWhenAllLinesAreBusyButAnAlertDoesNot(play):
    async def scenario(world):
        await world.redis.zadd(LIVE, {"someone": time.time() + 100})
        await world.due()
        await world.consume()
        assert world.twilio.placed == []
        await world.event(SOS, "sos.requested")
        await world.consume()
        assert [c.to for c in world.twilio.placed] == [CONTACT]

    play(scenario, env={"MAX_CONCURRENT_CALLS": "1"})


def testNoPhoneNumberIsUnreachableAndACancelledJourneyIsNotCalled(play):
    async def noPhone(world):
        await world.due()
        await world.consume()
        assert world.twilio.placed == [] and world.web.checkIn == "unreachable"

    async def cancelledMeanwhile(world):
        claim = world.web.claim
        world.web.claim = lambda body: (claim(body), setattr(world.web, "journey", "cancelled"))[0]
        await world.due()
        await world.consume()
        assert world.twilio.placed == []

    play(noPhone, phone=None, consent="declined")
    play(cancelledMeanwhile)


# ----- callbacks -----


def testLateRepeatedAndUnknownCallbacksChangeNothing(play):
    async def scenario(world):
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        await world.talk(call, "confirmed_safe")
        await world.status(call, "completed")
        before, log = await world.service.store.get(call.dialId), list(world.web.log)
        for status in ("completed", "ringing", "no-answer"):
            assert await world.status(call, status) == 204
        assert await world.service.store.get(call.dialId) == before and world.web.log == log
        stranger = SimpleNamespace(dialId="ci:other:0", sid="CA9")
        await world.status(stranger, "completed")
        await world.post("/twilio/amd/ci:other:0", {"CallSid": "CA9", "AnsweredBy": "human"})
        assert not await world.service.store.get("ci:other:0")

    play(scenario)


def testABadSignatureIsRefused(play):
    async def scenario(world):
        for path in (f"/twilio/status/{DIAL}", f"/twilio/amd/{DIAL}"):
            assert await world.post(path, {"CallSid": "CA1", "CallStatus": "ringing"}, signedWith="other") == 403

    play(scenario)


def testAnsweringMachineResultReachesTheLiveCall(play):
    async def scenario(world):
        heard = []

        async def onAmd(answeredBy):
            heard.append(answeredBy)

        await world.due()
        await world.consume()
        world.service.live[DIAL] = SimpleNamespace(audio=SimpleNamespace(on_amd_result=onAmd))
        await world.post(f"/twilio/amd/{DIAL}", {"CallSid": "CA1", "AnsweredBy": "machine_start"})
        assert heard == ["machine_start"]
        assert (await world.service.store.get(DIAL))["answered_by"] == "machine_start"

    play(scenario)


# ----- crashes -----


def testAnEventIsHandledAgainAfterACrashAndOnlyOnceAfterSuccess(play):
    async def scenario(world):
        world.web.down.add("claim")
        await world.due()
        await world.consume()
        assert world.twilio.placed == [] and (await world.redis.xpending(CHECKINS, "voice-workers"))["pending"] == 1
        world.web.down.clear()
        for consumer in world.another().consumers:  # claims it at once, instead of a minute later
            [entries] = [(await world.redis.xautoclaim(consumer.stream, "voice-workers", "w2", 0))[1]]
            await consumer.process(entries)
        assert len(world.twilio.placed) == 1
        await world.due()  # the relay delivers at least once
        await world.consume()
        assert world.web.names().count("claim") == 1

    play(scenario)


def testACrashDuringTheCallIsReportedFromTwiliosRecord(play):
    async def scenario(world):
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        await world.talk(call, None)
        call.status = "completed"  # and no callback ever arrives
        world.service = world.another()
        await world.later(RECHECK_S + 1)
        assert world.web.checkIn == "in_progress"  # the agent may still be writing its result
        await world.later(RECHECK_S + 1)
        assert world.web.checkIn == "uncertain" and len(world.twilio.placed) == 1
        await world.service.checkIns.sweep()  # the web app offers the retry: a new attempt, so a new call
        assert [c.dialId for c in world.twilio.placed] == [DIAL, f"ci:{CHECK_IN}:1"]

    play(scenario, retries=1)


def testALostLeaseIsTakenBackBeforeTheOutcome(play):
    async def scenario(world):
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        await world.talk(call, "confirmed_safe")
        world.web.checkIn = "pending"
        await world.status(call, "completed")
        assert world.web.checkIn == "confirmed_safe"

    play(scenario)


def testACallNobodyWantsAnyMoreIsHungUp(play):
    async def scenario(world):
        def taken(body):
            world.web.checkIn = "cancelled"
            return httpx.Response(409, text="cancelled")

        world.web.started = taken
        await world.due()
        await world.consume()
        assert world.twilio.hungUp == ["CA1"]

    play(scenario)


def testAConversationIsNeverHungUp(play):
    async def scenario(world):
        world.web.down.add("started")
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        await world.talk(call, None)
        world.web.down.clear()
        world.web.checkIn = "cancelled"
        await world.later(RECHECK_S + 1)
        assert world.twilio.hungUp == []

    play(scenario)


def testTheOutcomeWaitsWhileTheWebAppIsDown(play):
    async def scenario(world):
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        await world.talk(call, "confirmed_safe")
        world.web.down.add("outcome")
        with pytest.raises(RuntimeError):
            await world.status(call, "completed")
        world.web.down.clear()
        await world.later(RECHECK_S + 1)
        assert world.web.checkIn == "confirmed_safe"

    play(scenario)


# ----- escalation -----


async def missed(world):
    await world.due()
    await world.consume()
    [call] = world.twilio.to(TRAVELLER)
    await world.status(call, "no-answer")


def testTheLastMissedCheckInAlertsTheContactBeforeItIsRecorded(play):
    async def scenario(world):
        await missed(world)
        names = world.web.names()
        assert names.index("escalate") < names.index("outcome")
        [text] = world.twilio.texts
        assert text["to"] == CONTACT and "Asha" in text["body"] and "SOS" not in text["body"]
        [call] = world.twilio.to(CONTACT)
        await world.talk(call, "committed")
        await world.status(call, "completed")
        assert await world.redis.zcard(ESCALATIONS) == 0
        await world.later(LONGEST_CALL_S)
        assert len(world.twilio.texts) == len(world.twilio.to(CONTACT)) == 1

    play(scenario)


def testAMissedCheckInWithRetriesLeftAlertsNobody(play):
    async def scenario(world):
        await missed(world)
        assert (world.web.journey, world.web.checkIn) == ("active", "no_answer") and world.twilio.texts == []

    play(scenario, retries=1)


def testAskingForHelpAlertsTheContactWithTheTrueReason(play):
    async def scenario(world):
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        await world.talk(call, "help_requested")
        await world.status(call, "completed")
        assert [body["reason"] for name, body in world.web.log if name == "escalate"] == ["sos"]
        assert "asked NightShift for help" in world.twilio.texts[0]["body"]
        assert len(world.twilio.to(CONTACT)) == 1

    play(scenario, retries=2)


@pytest.mark.parametrize("broken", ["escalate", "outcome", "events", "call-context"])
def testAnAlertCutShortAnywhereIsFinishedWithOneTextAndOneCall(play, broken):
    async def scenario(world):
        await world.due()
        await world.consume()
        [call] = world.twilio.to(TRAVELLER)
        world.web.down.add(broken)
        with pytest.raises(RuntimeError):
            await world.status(call, "no-answer")
        world.web.down.clear()
        world.service = world.another()
        for attempt in range(4):
            await world.later(RECHECK_S + 1)
        assert world.web.journey == "escalated" and world.web.checkIn == "no_answer"
        assert len(world.twilio.texts) == len(world.twilio.to(CONTACT)) == 1
        assert world.web.kinds().count("contact_sms_sent") == 1

    play(scenario)


@pytest.mark.parametrize("web", [{"consent": "declined"}, {"consent": "pending"}, {"journey": "completed"}])
def testNoConsentOrAFinishedJourneyMeansNoTextAndNoCall(play, web):
    async def scenario(world):
        await world.event(SOS, "sos.requested")
        await world.consume()
        assert world.twilio.texts == world.twilio.placed == [] and world.web.kinds() == ["escalation_skipped"]
        assert await world.redis.zcard(ESCALATIONS) == 0

    play(scenario, **web)


def testAnUnreachedContactIsTriedAgainThenGivenUpOnRecord(play):
    async def scenario(world):
        await world.event(SOS, "sos.requested")
        await world.consume()
        for number in range(CALLS):
            calls = world.twilio.to(CONTACT)
            assert len(calls) == number + 1
            await world.status(calls[-1], "no-answer")
            await world.later(CALL_GAP_S - 5)
            assert len(world.twilio.to(CONTACT)) == number + 1
            await world.later(10)
        assert len(world.twilio.to(CONTACT)) == CALLS and len(world.twilio.texts) == 1
        assert world.web.kinds().count("contact_called") == CALLS and world.web.kinds()[-1] == "contact_not_reached"
        assert await world.redis.zcard(ESCALATIONS) == 0

    play(scenario)


def testANewSosAfterTheAlertIsOverAlertsAgainButNotWhileItIsRunning(play):
    async def scenario(world):
        await world.event(SOS, "sos.requested")
        await world.event(SOS, "sos.requested", eventId="pressed again")
        await world.consume()
        [first] = world.twilio.to(CONTACT)
        assert len(world.twilio.texts) == 1
        await world.talk(first, "committed")
        await world.status(first, "completed")
        await world.event(SOS, "sos.requested", eventId="an hour later")
        await world.consume()
        assert len(world.twilio.texts) == 2
        for number in range(CALLS):  # with the full number of tries
            assert len(world.twilio.to(CONTACT)) == number + 2
            await world.status(world.twilio.to(CONTACT)[-1], "busy")
            await world.later(CALL_GAP_S + 1)
        assert len(world.twilio.to(CONTACT)) == CALLS + 1 and world.web.kinds()[-1] == "contact_not_reached"

    play(scenario)


def testAFailedTextDoesNotStopTheCall(play):
    async def scenario(world):
        world.twilio.before.append(refusal(400, 21608))
        await world.event(SOS, "sos.requested")
        await world.consume()
        assert world.twilio.texts == [] and len(world.twilio.to(CONTACT)) == 1
        assert "contact_sms_failed" in world.web.kinds()

    play(scenario)


def testNoPhoneNumbersAreKeptInRedis(play):
    async def scenario(world):
        await missed(world)
        for key in await world.redis.keys("*"):
            if await world.redis.type(key) == "hash":
                assert not {TRAVELLER, CONTACT} & set((await world.redis.hgetall(key)).values()), key

    play(scenario)


# ----- the audio stream -----


class FakeSocket:
    def __init__(self, call, token=None, signedWith="secret"):
        signature = RequestValidator(signedWith).compute_signature(f"wss://{HOST}/ws/twilio", {})
        self.headers, self.closed, self.accepted = {"x-twilio-signature": signature}, None, False
        custom = {"dial_id": call.dialId, "token": token or call.token}
        start = {"streamSid": "MZ1", "callSid": call.sid, "customParameters": custom}
        self.messages = [
            '{"event": "connected", "protocol": "Call", "version": "1.0.0"}',
            json.dumps({"event": "start", "streamSid": "MZ1", "start": start}),
        ]

    async def accept(self):
        self.accepted = True

    async def close(self, code):
        self.closed = code

    async def iter_text(self):
        for message in self.messages:
            yield message


@pytest.fixture
def conversations(monkeypatch, tmp_path):
    """Replaces the audio pipeline: each call starts, reports `result`, and hangs up."""
    held = []

    class FakeCall:
        def __init__(self, context, *, onEffect, hooks, callId, escalation=None, **shared):
            self.context, self.onEffect, self.hooks, self.escalation = context, onEffect, hooks, escalation
            self.facts, self.amd = SimpleNamespace(resolution=None, journeyId=JOURNEY), []
            self.audio = SimpleNamespace(transport_params=dict, on_amd_result=self.onAmd)

        async def onAmd(self, answeredBy):
            self.amd.append(answeredBy)

        async def run(self, transport):
            await self.hooks.on_call_start()
            held.append(self)
            await self.onEffect({"kind": self.kind, "summary": "s", "data": {"result": self.result}})

    async def noTransport(arguments, parameters):
        return None

    checkIn = type("FakeCheckIn", (FakeCall,), {"kind": "checkin_result", "result": "confirmed_safe"})
    contact = type("FakeContact", (FakeCall,), {"kind": "contact_called", "result": "committed"})
    monkeypatch.setattr(dialer.stream, "CheckInCall", checkIn)
    monkeypatch.setattr(dialer.stream, "ContactCall", contact)
    monkeypatch.setattr(dialer.stream, "create_transport", noTransport)
    return held


def testTheStreamHoldsTheRightConversationAndItsResultIsRecorded(play, conversations, tmp_path):
    async def scenario(world):
        world.service.stream.logs = tmp_path
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        await world.post(f"/twilio/amd/{DIAL}", {"CallSid": call.sid, "AnsweredBy": "human"})
        await world.service.stream.open(FakeSocket(call))
        await world.status(call, "completed")
        assert conversations[0].amd == ["human"] and world.service.live == {}
        assert world.web.checkIn == "confirmed_safe" and world.web.kinds() == []

        await world.event(SOS, "sos.requested")
        await world.consume()
        [alert] = world.twilio.to(CONTACT)
        await world.service.stream.open(FakeSocket(alert))
        await world.status(alert, "completed")
        assert conversations[1].escalation["reason"] == "sos" and conversations[1].escalation["smsSentAt"]
        assert world.web.kinds().count("contact_called") == 1

    play(scenario)


def testAStrangerAWrongTokenAndAReplayAreRefused(play, conversations, tmp_path):
    async def scenario(world):
        world.service.stream.logs = tmp_path
        await world.due()
        await world.consume()
        [call] = world.twilio.placed
        stranger, guess = FakeSocket(call, signedWith="other"), FakeSocket(call, token="guess")
        for socket in (stranger, guess):
            await world.service.stream.open(socket)
            assert socket.closed == 1008
        assert not stranger.accepted and conversations == []
        await world.service.stream.open(FakeSocket(call))
        replay = FakeSocket(call)
        await world.service.stream.open(replay)
        assert replay.closed == 1008 and len(conversations) == 1

    play(scenario)


def testAChangedJourneyReachesTheLiveCall(play):
    async def scenario(world):
        told = []

        async def journeyChanged(context):
            told.append(context["status"])

        call = SimpleNamespace(facts=SimpleNamespace(journeyId=JOURNEY), journeyChanged=journeyChanged)
        world.service.live["x"] = call
        world.web.journey = "completed"
        await world.event(CHECKINS, "journey.updated")
        await world.consume()
        assert told == ["completed"]

    play(scenario)


def testTheAppStartsItsLoopsAndStops(play):
    async def scenario(world):
        async with world.service.app.router.lifespan_context(world.service.app):
            await world.due()
            for attempt in range(100):
                await asyncio.sleep(0.05)
                if world.twilio.placed:
                    break
        assert len(world.twilio.placed) == 1

    play(scenario)
