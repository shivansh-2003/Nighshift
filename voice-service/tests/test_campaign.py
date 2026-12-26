"""A whole campaign without the web app: the real dialer against the dummy layer 1 and a fake phone line."""

import asyncio
import json
import socket
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for module in ("pipecat", "twilio", "langgraph", "fakeredis"):
    pytest.importorskip(module)

import fakeredis  # noqa: E402

import campaign  # noqa: E402
from dialer.escalate import CALL_GAP_S, CALLS  # noqa: E402
from dialer.store import RECHECK_S  # noqa: E402
from dummy.layer1 import CAMPAIGNS, Layer1, openRun  # noqa: E402
from tests.fakes import CONTACT, TRAVELLER, FakeTwilio  # noqa: E402
from tests.test_dialer import World  # noqa: E402

NAME = "missedThenAlert"
GAP_S = CAMPAIGNS[NAME]["retryGapMin"] * 60


class Run(World):
    """One campaign, and what the people on the phone do."""

    async def begin(self, **rules):
        self.said = []
        runs = [await openRun(self.redis, {**CAMPAIGNS[NAME], **rules}, TRAVELLER, CONTACT)]
        self.serve(runs)
        await self.service.checkIns.sweep()

    def serve(self, runs):
        self.web = Layer1(self.redis, runs, say=self.said.append)
        self.web.ready.set()
        self.service = self.another()

    async def restart(self, **rules):
        """The same command again after a crash: only what is in Redis is left."""
        self.serve([await openRun(self.redis, {**CAMPAIGNS[NAME], **rules}, TRAVELLER, CONTACT)])

    async def wait(self, seconds):
        await self.later(seconds)
        await self.service.checkIns.sweep()

    async def ends(self, number, result=None, status="completed"):
        """The latest call to this number ends."""
        call = self.twilio.to(number)[-1]
        if result:
            await self.talk(call, result)
        await self.status(call, status)

    def calls(self):
        return len(self.twilio.to(TRAVELLER)), len(self.twilio.texts), len(self.twilio.to(CONTACT))

    async def over(self):
        return await campaign.finished(self.service, self.web)


@pytest.fixture
def play(monkeypatch):
    clock, real = [0.0], time.time
    monkeypatch.setattr(time, "time", lambda: real() + clock[0])

    def run(scenario):
        async def go():
            await scenario(Run(fakeredis.FakeAsyncRedis(decode_responses=True), clock, Layer1(None, [])))

        asyncio.run(go())

    return run


def testNeverAnsweringRingsThreeTimesThenTextsAndCallsTheContactOnce(play):
    async def scenario(run):
        await run.begin()
        for number in (1, 2, 3):
            assert run.calls() == (number, 0, 0)
            await run.ends(TRAVELLER, status="no-answer")
            if number < 3:
                await run.wait(GAP_S - 5)
                assert run.calls() == (number, 0, 0)  # the wait between calls is kept
                await run.wait(10)
        assert run.calls() == (3, 1, 1) and not await run.over()
        await run.ends(CONTACT, "committed")
        assert await run.over() and run.web.result() == "contact alerted: committed"
        await run.wait(3600)
        assert run.calls() == (3, 1, 1)

    play(scenario)


def testSafeOnTheSecondCallStopsEverything(play):
    async def scenario(run):
        await run.begin()
        await run.ends(TRAVELLER, status="busy")
        assert not await run.over()
        await run.wait(GAP_S + 1)
        await run.ends(TRAVELLER, "confirmed_safe")
        assert await run.over() and run.web.result() == "safe"
        await run.wait(3600)
        assert run.calls() == (2, 0, 0)

    play(scenario)


def testHelpAlertsTheContactAtOnceWithTheTrueReason(play):
    async def scenario(run):
        await run.begin()
        await run.ends(TRAVELLER, "help_requested")
        assert run.calls() == (1, 1, 1) and "asked NightShift for help at" in run.twilio.texts[0]["body"]

    play(scenario)


def testAContactWhoIsNeverReachedEndsTheCampaignAndSaysSo(play):
    async def scenario(run):
        await run.begin(callAttempts=1)
        await run.ends(TRAVELLER, status="no-answer")
        for _ in range(CALLS):
            await run.ends(CONTACT, status="no-answer")
            await run.wait(CALL_GAP_S + 1)
        assert await run.over() and run.web.result() == "THE CONTACT WAS NOT REACHED"

    play(scenario)


def testACallThatCouldNotBePlacedIsTriedAgainWhenTheClaimRunsOut(play):
    async def scenario(run):
        run.twilio.before.append(ConnectionError("Twilio is down"))
        await run.begin()
        assert run.calls() == (0, 0, 0)
        await run.wait(61)  # the claim has run out, and the reconciler has seen that nothing rang
        await run.wait(1)
        assert run.calls() == (1, 0, 0)

    play(scenario)


def testNoPhoneNumberIsStoredAndAFinishedCampaignStartsAfresh(play):
    async def scenario(run):
        await run.begin()
        [key] = await run.redis.keys("campaign:*")
        stored = await run.redis.get(key)
        assert TRAVELLER not in stored and CONTACT not in stored
        await run.ends(TRAVELLER, "confirmed_safe")
        first = json.loads(stored)["context"]["journey_id"]
        await run.web.forget()
        again = await openRun(run.redis, CAMPAIGNS[NAME], TRAVELLER, CONTACT)
        assert again["context"]["journey_id"] != first

    play(scenario)


def testTheStoryIsTold(play):
    async def scenario(run):
        await run.begin(callAttempts=2)
        await run.ends(TRAVELLER, status="no-answer")
        await run.wait(GAP_S + 1)
        await run.ends(TRAVELLER, status="no-answer")
        story = "\n".join(run.said)
        for line in ("call 1 of 2", "no answer", "call 2 of 2", "Alerting the contact", "SMS sent to Priya"):
            assert line in story

    play(scenario)


# ----- the command -----


ENV = {
    "TWILIO_AUTH_TOKEN": "secret",
    "TWILIO_FROM_NUMBER": "+12025550000",
    "VOICE_PUBLIC_URL": "https://voice.example.com",
    "DIAL_ALLOWLIST": f"{TRAVELLER},{CONTACT}",
}


def command(monkeypatch, *, tunnel=True, env=None, before=None):
    """campaign.main() with a real local server, a fake Twilio, and a tunnel that works or doesn't."""
    twilio, redisClient = FakeTwilio(), fakeredis.FakeAsyncRedis(decode_responses=True)

    async def tunnelWorks(host, serverId, path):
        return tunnel

    monkeypatch.setattr(campaign, "tunnelWorks", tunnelWorks)
    with socket.socket() as free:
        free.bind(("localhost", 0))
        port = free.getsockname()[1]

    async def go():
        if before:
            await before(redisClient)
        running = campaign.main({**ENV, **(env or {})}, CAMPAIGNS[NAME], TRAVELLER, CONTACT, redisClient, twilio, port)
        return await asyncio.wait_for(running, 1.5)

    return twilio, go


def testNothingIsDialledWhenTheTunnelLeadsElsewhere(monkeypatch, capsys):
    twilio, go = command(monkeypatch, tunnel=False)
    asyncio.run(go())
    assert twilio.placed == [] and "didn't dial" in capsys.readouterr().out


def testStoppingHangsUpTheRingingPhone(monkeypatch):
    twilio, go = command(monkeypatch)
    with pytest.raises(TimeoutError):  # stopped from outside, like Ctrl-C
        asyncio.run(go())
    assert [call.to for call in twilio.placed] == [TRAVELLER] and twilio.hungUp == ["CA1"]


@pytest.mark.parametrize("env", [{"DIAL_ALLOWLIST": TRAVELLER}, {"DIAL_ALLOWLIST": "", "APP_ENV": "production"}])
def testOnlyAllowedNumbersEvenInProduction(monkeypatch, env):
    twilio, go = command(monkeypatch, env=env)
    with pytest.raises(SystemExit, match="DIAL_ALLOWLIST"):
        asyncio.run(go())
    assert twilio.placed == []


def testTheWebAppsRedisIsRefused(monkeypatch):
    async def webAppWasHere(redisClient):
        await redisClient.xadd("voice:checkins", {"type": "checkin.due"})

    twilio, go = command(monkeypatch, before=webAppWasHere)
    with pytest.raises(SystemExit, match="web app"):
        asyncio.run(go())
    assert twilio.placed == []


def testTheTimeLimitAlertsBeforeTheCallsAreUsedUp(play):
    async def scenario(run):
        await run.begin(callAttempts=5, retryGapMin=2, timeLimitMin=3)
        await run.ends(TRAVELLER, status="no-answer")
        assert run.calls() == (1, 0, 0)  # the next call starts after 2 minutes, inside the limit
        await run.wait(GAP_S + 1)
        await run.ends(TRAVELLER, status="no-answer")
        assert run.calls() == (2, 1, 1)  # the one after that would start after 4

    play(scenario)


@pytest.mark.parametrize("result, status", [("uncertain", "completed"), (None, "failed"), (None, "busy")])
def testEveryKindOfMissedCallIsTriedAgainThenAlerts(play, result, status):
    async def scenario(run):
        await run.begin(callAttempts=2)
        await run.ends(TRAVELLER, result, status)
        assert run.calls() == (1, 0, 0)
        await run.wait(GAP_S + 1)
        await run.ends(TRAVELLER, result, status)
        assert run.calls() == (2, 1, 1)

    play(scenario)


def testVoicemailCountsAsMissed(play):
    async def scenario(run):
        await run.begin(callAttempts=1)
        [call] = run.twilio.placed
        await run.post(f"/twilio/amd/{call.dialId}", {"CallSid": call.sid, "AnsweredBy": "machine_start"})
        await run.talk(call, None)
        await run.status(call, "completed")
        await run.wait(RECHECK_S + 1)  # no result came from the agent
        assert run.calls() == (1, 1, 1)

    play(scenario)
