"""Whole conversations through the graph with a fake model: events in, speech, effects and result out."""

import asyncio
import re
from datetime import datetime

import pytest
from langchain_core.messages import AIMessageChunk

from agent.facts import buildIncidentFacts
from agent.graph import CallContext, buildGraph
from agent.scripts import Scripts
from agent.tests.test_facts_scripts import NOW, context
from agent.tools import FAILURES

SMS = {"smsSentAt": NOW}
PROMISE = re.compile(r"someone else|(?:another|next) (?:contact|person|way)")


class FakeModel:
    """Returns queued turns: "text", ("tool", {args}), a list of those, or an exception to raise."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.prompts = []

    def bind_tools(self, tools):
        self.offered = [t["function"]["name"] for t in tools]
        return self

    async def astream(self, messages):
        self.prompts.append(messages)
        turn = self.turns.pop(0)
        for part in turn if isinstance(turn, list) else [turn]:
            if isinstance(part, Exception):
                raise part
            if isinstance(part, str):
                for word in part.split(" "):
                    yield AIMessageChunk(content=word + " ")
            else:
                yield AIMessageChunk(content="", tool_calls=[{"name": part[0], "args": part[1], "id": "1"}])


class Call:
    """Drives one call. Everything the bot says is heard in full unless `heard` says otherwise."""

    def __init__(self, *turns, callContext=None, now: datetime = NOW, **facts):
        self.graph = buildGraph()
        self.model = FakeModel(turns)
        self.facts = buildIncidentFacts(callContext or context(), **facts)
        self.now = now
        self.said = ""
        self.effects, self.ends, self.holds = [], [], []

    def run(self, event):
        async def go():
            said = []
            config = {"configurable": {"thread_id": "c"}, "recursion_limit": 10}
            async for chunk in self.graph.astream(
                {"event": event},
                config,
                context=CallContext(self.facts, self.model, self.now),
                stream_mode="custom",
            ):
                said += [chunk["say"]] if "say" in chunk else []
                self.effects += [chunk["effect"]] if "effect" in chunk else []
                self.ends += [chunk["end"]] if "end" in chunk else []
                self.holds += [chunk["hold"]] if "hold" in chunk else []
            return " ".join("".join(said).split())

        self.said = asyncio.run(go())
        return self.said

    def start(self):
        return self.run({"kind": "call_started"})

    def user(self, text, heard=None):
        return self.run(
            {
                "kind": "user_turn",
                "text": text,
                "heard": self.said if heard is None else heard,
                "history": [{"role": "user", "content": text}],
            }
        )

    def hangUp(self, reason="client_disconnected", heard=None):
        self.run({"kind": "call_ended", "reason": reason, "heard": self.said if heard is None else heard})
        return [e for e in self.effects if e["kind"] == "contact_called"][-1]

    @property
    def scripts(self):
        return Scripts(self.facts, self.now)


CONFIRM = ("confirm_contact", {"method": "name"})


def briefed(*turns, **kwargs):
    """A call where the briefing has just been spoken."""
    call = Call(CONFIRM, *turns, **kwargs)
    call.start()
    call.user("Yes, speaking")
    return call


# ----- greeting -----


def testHappyPathEndsCommitted():
    call = Call(CONFIRM, "Okay.", ("record_contact_action", {"action": "calling_traveller"}), ("end_call", {}), **SMS)
    assert call.start() == "Am I speaking with Priya?"
    briefing = call.user("Yes, speaking")
    assert briefing.startswith("Thank you. I'm an automated safety assistant.")
    assert "hasn't answered" in briefing and briefing.endswith("do you have a question?")
    assert "Can you try calling Asha" in call.user("No questions")
    assert "You're calling Asha now." in call.user("I'll call her")
    assert call.user("No, thank you") == "Thank you, Priya. Goodbye."
    assert call.ends == ["committed"]
    event = call.hangUp("committed")
    assert event["data"]["result"] == "committed" and event["data"]["contact_action"] == "calling_traveller"


def testNothingIsRevealedBeforeConfirmation():
    call = Call("I'm NightShift's automated safety assistant. Am I speaking with Priya?")
    call.start()
    call.user("Who is this?")
    prompt = str(call.model.prompts[0])
    for secret in ("Office", "Home", "10:00", "check-in", "sister"):
        assert secret not in prompt


def testConfirmationNeedsTheQuestionToHaveBeenHeard():
    call = Call(CONFIRM)
    call.start()
    assert call.user("Yes?", heard="Hello, this is") == "Am I speaking with Priya?"


def testNamingThemselvesConfirmsWithoutTheQuestion():
    call = Call(("confirm_contact", {"method": "self_identified"}))
    call.start()
    assert "trusted contact" in call.user("Hi, Priya here", heard="Hello")


def testRelationshipMustMatch():
    wrong = Call(("confirm_contact", {"method": "relationship"}))
    wrong.start()
    assert "Could you put Priya on?" in wrong.user("I'm her neighbour")
    right = Call(("confirm_contact", {"method": "relationship"}))
    right.start()
    assert "trusted contact" in right.user("I'm her sister")


@pytest.mark.parametrize(
    "said",
    [
        "This is her husband",
        "No, I'm her mother",
        "She's not here",
        "yes, her brother speaking",
        "I'm a friend of Priya",
        "This is Priya's phone",
        "There's no Priya here",
    ],
)
def testSomeoneElseIsNeverBriefedEvenIfTheModelConfirms(said):
    call = Call(("confirm_contact", {"method": "self_identified"}))
    call.start()
    assert call.user(said) == "I can only share this with Priya. Could you put Priya on? It's urgent."


@pytest.mark.parametrize("said", ["What? I can't hear you", "Who's speaking?", "What is this about?", "Tell me"])
def testOnlyAClearYesConfirmsEvenIfTheModelConfirms(said):
    call = Call(CONFIRM)
    call.start()
    assert call.user(said) == "Am I speaking with Priya?"


@pytest.mark.parametrize(
    "said",
    [
        "This is she",
        "Yeah, who's this?",
        "That's me",
        "I am",
        "Yep",
        "Yes, this is she",
        "Speaking, no problem",
        "Priya here, I'm with my husband",
    ],
)
def testTheRightPersonStillGetsThrough(said):
    call = Call(CONFIRM)
    call.start()
    assert "trusted contact" in call.user(said)


@pytest.mark.parametrize(
    "reason, result",
    [
        ("wrong_person", "wrong_person"),
        ("not_available", "not_available"),
        ("declined", "declined"),
        ("child_or_unclear", "not_available"),
        ("bad_audio", "not_available"),
        ("made_up", "not_available"),
    ],
)
def testGreetingFailureEndsWithoutBriefing(reason, result):
    call = Call("Am I speaking with Priya?", ("mark_failed", {"reason": reason}))
    call.start()
    call.user("hmm")
    said = call.user("something")
    assert "Goodbye" in said and "Asha" not in said and call.ends == [result]
    assert call.hangUp(result)["data"]["result"] == result


def testAfterSomeoneElseAnsweredTheQuestionMustBeAskedAgain():
    call = Call("Could you put Priya on?", CONFIRM, CONFIRM)
    call.start()
    call.user("This is her husband.")
    assert call.user("Yes.") == "Am I speaking with Priya?"
    assert "trusted contact" in call.user("Yes.")


def testSomeoneElseGetsOneChanceToFetchTheContact():
    fail = ("mark_failed", {"reason": "not_available"})
    call = Call(fail, fail)
    call.start()
    assert "Could you put Priya on?" in call.user("Mummy is in the shower") and call.ends == []
    call.user("I can't")
    assert call.ends == ["not_available"]


def testHoldIsCappedAndAcknowledged():
    call = Call(("hold", {"seconds": 600}))
    call.start()
    assert call.user("One second") == "Sure, I'll wait." and call.holds == [60]


def testGreetingTurnCapEndsTheCall():
    call = Call(*["Am I speaking with Priya?"] * 7)
    call.start()
    for _ in range(6):
        call.user("what?")
        assert call.ends == []
    assert "Goodbye" in call.user("what?") and call.ends == ["not_available"]


def testConfirmingOnTheLastTurnIsNotCutOff():
    call = Call(*["Am I speaking with Priya?"] * 6, CONFIRM)
    call.start()
    for _ in range(6):
        call.user("what?")
    assert "trusted contact" in call.user("Yes, this is Priya.") and call.ends == []


# ----- briefing -----


def heardUpTo(call, key):
    """What was played when the contact cut in partway through the segment `key`."""
    texts = [call.scripts.confirmed()]
    for name, text in call.scripts.briefingSegments():
        if name == key:
            return " ".join([*texts, " ".join(text.split()[:3])])
        texts.append(text)


def testBargeInAnswersThenResumesAtTheCutSentence():
    call = briefed("It was at 9:45 PM.")
    said = call.user("when did you last hear?", heard=heardUpTo(call, "safe"))
    assert said.startswith("It was at 9:45 PM. The last confirmed check-in")
    assert "travelling" not in said and said.endswith("do you have a question?")


def testWhereQuestionDoesNotRepeatTheLocation():
    call = briefed("I don't have Asha's location.")
    said = call.user("where is she?", heard=heardUpTo(call, "safe"))
    assert said.count("location") == 1


def testWaitPausesAndResumesWithoutTheModel():
    call = briefed()
    cut = heardUpTo(call, "journey")
    assert call.user("wait", heard=cut) == "Sure, I'll wait." and call.holds == [30]
    said = call.user("okay go on")
    assert said.startswith("As I was saying, Asha was travelling") and "hasn't answered" not in said


def testRepeatReplaysTheCutSentenceOrEverything():
    call = briefed()
    assert call.user("sorry, repeat that", heard=heardUpTo(call, "safe")).startswith("The last confirmed")
    assert "hasn't answered" in call.user("can you repeat that?")


def testFourthRepeatOffersTheText():
    call = briefed(**SMS)
    for _ in range(3):
        assert "by text too" not in call.user("repeat that please")
    assert "by text too" in call.user("repeat that please")


def testPanicGetsOneCalmLineAndTheLocation():
    call = briefed()
    said = call.user("oh my god", heard=heardUpTo(call, "journey"))
    assert said.startswith("I know this is worrying.") and "location" in said and "travelling" not in said


def testActionMidBriefingIsRecorded():
    call = briefed(("record_contact_action", {"action": "going_to_location"}))
    assert "You're going there now." in call.user("I'm going there now", heard=heardUpTo(call, "safe"))


def testModelFailureMidBriefingStillDeliversTheRest():
    call = briefed(TimeoutError())
    assert "The last confirmed" in call.user("is she with someone?", heard=heardUpTo(call, "safe"))


# ----- questions -----


def testUnknownQuestionIsLoggedAndNeverSilent():
    call = briefed("I don't know that. I only have what the app recorded.", "At 9:45 PM.")
    assert call.user("who is she with?").startswith("I don't know that.")
    call.user("when was the last check-in?")
    assert call.hangUp()["data"]["unanswered"] == ["who is she with?"]


def testActionQuestionIsAskedOnce():
    call = briefed("At 9:45 PM.", "At 9:45 PM.")
    assert "Can you try calling Asha" in call.user("when?")
    assert "Can you try calling Asha" not in call.user("when again?")


def testActionQuestionCutOffBeforeItPlayedIsAskedAgain():
    call = briefed("At 9:45 PM.", "I don't have it.", ("finish_questions", {}), ("finish_questions", {}))
    call.user("when?")
    assert "Can you try calling Asha" in call.user("where?", heard="At 9:45 PM. Can you try")
    assert call.user("no questions", heard="I don't have it.") == call.scripts.actionQuestion()
    assert call.user("not really").startswith("To recap.")


def testActionQuestionHeardOnceIsNotAskedAgainLater():
    call = briefed("At 9:45 PM.", "At 9:45 PM.", "At 9:45 PM.")
    call.user("when?")
    call.user("when again?", heard="At 9:45 PM. Can you try calling Asha, or go there, now?")
    assert "Can you try calling Asha" not in call.user("sorry, when?")


def testDecliningEndsTheCallAndPromisesNoOneElse():
    call = briefed(("request_next_contact", {"reason": "cannot_help"}))
    said = call.user("I'm abroad, I can't help")
    assert "Goodbye" in said and "112" in said and not PROMISE.search(said)
    assert call.ends == ["declined"] and call.hangUp("declined")["data"]["result"] == "declined"


def testNoLinePromisesAnotherContact():
    """There is only one contact, so nobody else will be called."""
    lines = briefed().scripts
    for said in [lines.actionQuestion(), *(lines.exitLine(reason) for reason in FAILURES)]:
        assert not PROMISE.search(said), said


def testFinishingWithoutAnActionAsksForOneFirst():
    call = briefed(("finish_questions", {}), ("finish_questions", {}))
    assert call.user("no questions") == call.scripts.actionQuestion()
    assert call.user("not really").startswith("To recap.")


def testYesToRepeatReplaysTheBriefing():
    call = briefed(("repeat_briefing", {}))
    assert "hasn't answered" in call.user("yes please")


def testUnsafeModelSpeechNeverLeavesTheGraph():
    call = briefed("Yes, the police are on the way.")
    said = call.user("did you call the police?")
    assert "on the way" not in said and "haven't contacted the police" in said


def testModelFailureOrEmptyReplyIsNeverSilent():
    call = briefed(TimeoutError(), "")
    assert call.user("when?") == "Sorry, I didn't get that. Could you say it again?"
    assert call.user("when?") == "Sorry, I didn't get that. Could you say it again?"


def testUnknownActionFallsBackToOther():
    call = briefed(("record_contact_action", {"action": "send_drone", "detail": "x"}))
    call.user("I'll send my drone")
    assert call.hangUp()["data"]["contact_action"] == "other"


# ----- closing -----


def closing(*turns, **kwargs):
    call = briefed(("record_contact_action", {"action": "calling_traveller"}), *turns, **kwargs)
    call.user("I'll call her")
    return call


def testOneMoreThingReopensQuestionsTwice():
    reopen, done = ("reopen_questions", {}), ("record_contact_action", {"action": "calling_traveller"})
    call = closing(reopen, "At 9:45 PM.", done, reopen, "At 9:45 PM.", done, reopen)
    for _ in range(2):
        assert "9:45 PM" in call.user("wait, when was the last check-in?")
        call.user("okay calling")
    assert "Goodbye" in call.user("one more thing") and call.ends == ["committed"]


def testCorrectingTheRecapChangesTheAction():
    call = closing(("record_contact_action", {"action": "calling_police"}))
    assert "You're calling 112." in call.user("no, I said I'd call the police")
    assert call.hangUp()["data"]["contact_action"] == "calling_police"


def testQuietContactInClosingGetsAGoodbye():
    call = closing()
    assert "Goodbye" in call.run({"kind": "silence"}) and call.ends == ["committed"]


# ----- events and results -----


def testTravellerSafeMidCallEndsIt():
    call = briefed()
    call.facts = buildIncidentFacts(context(status="completed"))
    assert "Good news. Asha has just marked the journey as finished" in call.run({"kind": "journey_update"})
    assert call.hangUp("cancelled_safe")["data"]["result"] == "cancelled_safe"


def testTravellerSafeBeforeConfirmationRevealsNothing():
    call = Call()
    call.start()
    call.facts = buildIncidentFacts(context(status="completed"))
    said = call.run({"kind": "journey_update"})
    assert "Asha" not in said and "Goodbye" in said and call.ends == ["cancelled_safe"]


def testNewLocationIsAnnouncedOnlyAfterConfirmation():
    place = {"label": "Domlur", "recorded_at": "2026-12-21T16:45:00Z"}
    moved = buildIncidentFacts(context(last_location=place, share_location=True))
    call = briefed()
    call.facts = moved
    assert "near Domlur, from 1 minute ago" in call.run({"kind": "journey_update", "moved": True})
    early = Call()
    early.start()
    early.facts = moved
    assert early.run({"kind": "journey_update", "moved": True}) == ""


@pytest.mark.parametrize(
    "reason, upTo, result",
    [
        ("client_disconnected", "journey", "hung_up_before_briefing"),
        ("client_disconnected", "done", "hung_up_after_briefing"),
        ("no_response:possible_emergency", "journey", "no_answer"),
        ("no_response:possible_emergency", "done", "acknowledged_no_action"),
        ("max_duration", "done", "acknowledged_no_action"),
        ("audio_failure:tts", "done", "failed"),
    ],
)
def testResultFollowsWhatWasHeard(reason, upTo, result):
    call = briefed()
    assert call.hangUp(reason, heard=heardUpTo(call, upTo))["data"]["result"] == result


def testVoicemailAndEarlyHangUp():
    voicemail = Call()
    assert voicemail.hangUp("voicemail")["data"]["result"] == "voicemail"
    early = Call()
    early.start()
    assert early.hangUp()["data"]["result"] == "hung_up_before_briefing"


def testHangUpAfterAnActionIsCommitted():
    assert closing().hangUp()["data"]["result"] == "committed"


def testNothingIsSaidAfterTheEnd():
    call = briefed(("request_next_contact", {}))
    call.user("I can't help")
    assert call.user("hello?") == "" and len(call.ends) == 1


def testAQuestionIsNeverTakenAsACommitment():
    call = briefed(("record_contact_action", {"action": "calling_traveller"}))
    said = call.user("Can you call her for me?")
    assert "You're calling Asha" not in said and said and call.hangUp()["data"]["result"] == "hung_up_after_briefing"


# ----- from the review: who is on the line -----


@pytest.mark.parametrize(
    "relationship, said",
    [
        ("sister", "Yes, speaking. What's wrong?"),
        ("sister", "Yes this is Priya, what's wrong?"),
        ("sister", "Yes this is Priya Sharma"),
        ("sister", "Hi, Priya here."),
        ("sister", "No no, this is Priya."),
        ("mother", "Yes, is my daughter okay?"),
        ("mother", "Yes, I'm her mom"),
        ("best friend", "Yes, I'm her friend"),
    ],
)
def testTheContactIsNotBlocked(relationship, said):
    callContext = context()
    callContext["escalation_contact"]["relationship"] = relationship
    call = Call(CONFIRM, callContext=callContext)
    call.start()
    assert "trusted contact" in call.user(said)


@pytest.mark.parametrize(
    "said",
    [
        "No, I'm her sister",
        "Priya? No, she's out",
        "Priya is sleeping",
        "Yes, this is her assistant",
        "I'm the babysitter, her sister went out",
        "Yes, she's in the shower",
        "She's busy right now",
    ],
)
def testSomeoneElseIsNotBriefedAndGetsTimeToFetchThem(said):
    call = Call(CONFIRM)
    call.start()
    assert "trusted contact" not in call.user(said) and call.holds == [30]


def testAYesOnlyCountsRightAfterTheIdentityQuestion():
    call = Call(("hold", {"seconds": 30}), CONFIRM, "Could you put Priya on?", CONFIRM)
    call.start()
    call.user("Hold on, let me check")
    assert call.user("Yes?", heard="Sure, I'll wait. Are you there?") == "Am I speaking with Priya?"
    call.user("What?")
    assert call.user("Yes, sure") == "Am I speaking with Priya?"


# ----- from the review: silence, commitments, repeats -----


def testSilencePromptKeepsTheBriefingCursor():
    call = briefed("Okay.")
    played = call.said
    call.run({"kind": "silence"})
    assert "Can you try calling" in call.user("Yes, I'm here", heard=played + " Are you there?")
    quiet = briefed()
    played = quiet.said
    quiet.run({"kind": "silence"})
    assert quiet.hangUp("no_response:x", heard=played + " Are you there?")["data"]["result"] == "acknowledged_no_action"


def testClosingLetsThemTakeItBack():
    call = closing(("request_next_contact", {"reason": "cannot_help"}))
    call.user("Actually no, I can't call her")
    assert call.ends == ["declined"]


def testSayingTheyCannotWhileLeavingIsNotACommitment():
    call = closing(("end_call", {}))
    call.user("Sorry, I can't do it after all. Bye")
    assert call.ends == ["acknowledged_no_action"]


def testAQuestionInClosingIsNotACommitment():
    call = closing(("record_contact_action", {"action": "calling_police"}))
    assert "You're calling 112" not in call.user("Should I call the police?")


@pytest.mark.parametrize("action", ["staying_available", "other"])
def testOnlyRealActionsStopOtherContactsBeingCalled(action):
    call = briefed(("record_contact_action", {"action": action}))
    call.user("I'll keep my phone on")
    assert call.hangUp()["data"]["result"] == "hung_up_after_briefing"


def testNoNeedToRepeatIsNotARepeat():
    call = briefed(("record_contact_action", {"action": "calling_traveller"}))
    assert call.user("No need to repeat, I'll call her now").startswith("To recap.")


def testWhereWasSheGoingKeepsTheLocation():
    call = briefed("To Home.")
    assert "location" in call.user("where was she going?", heard=heardUpTo(call, "safe"))


def testNoPromiseOfTextsNothingSends():
    call = briefed("Okay.", **SMS)
    call.user("I never got a text")
    assert "resend_sms" not in call.model.offered and "text you" not in call.scripts.goodbye()


def testASlowModelIsCutOffAndTheBotStillSpeaks(monkeypatch):
    class Stuck(FakeModel):
        async def astream(self, messages):
            await asyncio.sleep(30)
            yield AIMessageChunk(content="late")

    monkeypatch.setattr("agent.agents.base.FIRST_SENTENCE_S", 0.05)
    call = briefed()
    call.model = Stuck([])
    assert call.user("when?") == "Sorry, I didn't get that. Could you say it again?"
