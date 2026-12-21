"""IncidentFacts and the fixed lines: pure, no LLM."""

from copy import deepcopy
from datetime import UTC, datetime

from agent.facts import buildIncidentFacts
from agent.scripts import Scripts
from dummy import SCENARIOS

NOW = datetime(2026, 12, 21, 16, 46, tzinfo=UTC)


def context(**changes):
    return {**deepcopy(SCENARIOS["contactAlert"]["callContext"]), **changes}


def segments(callContext, **kwargs):
    return dict(Scripts(buildIncidentFacts(callContext, **kwargs), NOW).briefingSegments())


def testMissedCheckinIsNeverWordedAsDanger():
    said = segments(context())
    assert said["what"] == "Asha hasn't answered a safety check-in call, at 10:00 PM."
    assert said["journey"] == "Asha was travelling by cab from Office to Home. The expected arrival time is 10:30 PM."
    assert said["safe"] == "The last confirmed check-in was at 9:45 PM."
    assert "danger" not in " ".join(said.values()) and "missing" not in " ".join(said.values())


def testUncertainCheckinsAreNotCalledUnanswered():
    callContext = context()
    callContext["checkins"][0]["status"] = "uncertain"
    assert segments(callContext)["what"] == (
        "Asha hasn't confirmed being safe on 2 safety check-in calls, at 9:45 PM and 10:00 PM."
    )


def testSosWinsAndAddsTheMissedCheckins():
    at = datetime(2026, 12, 21, 16, 42, tzinfo=UTC)
    said = segments(context(), reason="sos", reasonAt=at)["what"]
    assert said.startswith("Asha pressed the SOS button in the NightShift app at 10:12 PM, 4 minutes ago.")
    assert "hasn't answered" in said


def testReasonComesFromTheLogWhenEscalationGivesNone():
    log = [
        {"occurred_at": "2026-12-21T16:42:00Z", "kind": "help_requested", "summary": "s", "provenance": "user_reported"}
    ]
    facts = buildIncidentFacts(context(recent_events=log))
    assert facts.reason == "help_requested" and facts.reasonAt.minute == 42


def testNoLocationIsSaidPlainlyAndNotRepeated():
    said = segments(context())
    assert said["where"] == "I don't have Asha's location." and "whereAgain" not in said


def testLocationIsHedgedWithItsAge():
    place = {"label": "MG Road", "recorded_at": "2026-12-21T16:06:00Z"}
    said = segments(context(last_location=place, share_location=True))
    assert said["where"] == "Asha's last known location is near MG Road, from 40 minutes ago. It's approximate."
    assert said["whereAgain"] == "Again, last known near MG Road."


def testLocationNeedsConsentAndAPlaceName():
    place = {"label": "MG Road", "recorded_at": "2026-12-21T16:06:00Z"}
    assert buildIncidentFacts(context(last_location=place)).location is None
    assert buildIncidentFacts(context(last_location={"lat": 1, "lng": 2}, share_location=True)).location is None


def testTextIsOnlyClaimedWhenItWasSent():
    assert "text" not in segments(context())["done"]
    assert "I've sent you a text" in segments(context(), smsSentAt=NOW)["done"]
    assert "I haven't contacted the police." in segments(context())["done"]


def testMissingOptionalFieldsStillReadAsSentences():
    said = segments(context(last_confirmed_checkin_at=None, travel_mode=None, checkins=[], destination_label=None))
    assert "None" not in " ".join(said.values())
    assert said["safe"] == "There is no confirmed check-in on this journey yet."


def testPromptFactsHoldNoPhoneNumbers():
    assert "+1202" not in Scripts(buildIncidentFacts(context()), NOW).factsText()


def testClosedJourneySaysOnlyWhatTheAppRecorded():
    def resolved(callContext):
        return Scripts(buildIncidentFacts(callContext), NOW).resolved()

    assert "Good news" in resolved(context(status="completed"))
    assert "Good news" not in resolved(context(status="cancelled"))
    assert buildIncidentFacts(context()).resolution is None


def testConfirmedSafeAfterTheAlertResolvesIt():
    at = datetime(2026, 12, 21, 16, 10, tzinfo=UTC)
    safe = buildIncidentFacts(context(last_confirmed_checkin_at="2026-12-21T16:20:00Z"), reasonAt=at)
    assert safe.resolution == "confirmed_safe"
