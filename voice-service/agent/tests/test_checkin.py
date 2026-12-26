"""The check-in conversation: safe only when the words and the model agree, and danger words are never dropped."""

import asyncio

import pytest

from agent.checkin.answers import wordsSay
from agent.checkin.graph import MAX_TRIES, buildCheckInGraph
from agent.facts import buildIncidentFacts
from agent.state import CallContext
from agent.tests.test_facts_scripts import NOW, context
from agent.tests.test_graph import FakeModel

OKAY = "Hi, it's NightShift, checking in on your journey. Are you okay?"
SAFE, HELP, NOT_THEM = ("confirm_safe", {}), ("need_help", {}), ("someone_else", {})


class CheckIn:
    def __init__(self, *turns):
        self.graph, self.model = buildCheckInGraph(), FakeModel(turns)
        self.said, self.ends, self.effects, self.emergency = OKAY, [], [], False

    def run(self, **event):
        async def go():
            said = []
            settings = {"configurable": {"thread_id": "c"}}
            given = CallContext(buildIncidentFacts(context()), self.model, NOW)
            event["emergency"] = self.emergency
            async for chunk in self.graph.astream({"event": event}, settings, context=given, stream_mode="custom"):
                said += [chunk["say"]] if "say" in chunk else []
                self.ends += [chunk["end"]] if "end" in chunk else []
                self.effects += [chunk["effect"]] if "effect" in chunk else []
            return " ".join("".join(said).split())

        self.said = asyncio.run(go())
        return self.said

    def user(self, text, heard=None, emergency=False):
        self.emergency = self.emergency or emergency  # the audio layer keeps its flag for the whole call
        history = [{"role": "user", "content": text}]
        return self.run(kind="user_turn", text=text, heard=self.said if heard is None else heard, history=history)

    def result(self, reason="client_disconnected"):
        self.run(kind="call_ended", reason=reason, heard="")
        assert [e["kind"] for e in self.effects] == ["checkin_result"]
        return self.effects[0]["data"]["result"]


@pytest.mark.parametrize(
    "text",
    [
        "Yes.",
        "Yeah, I'm fine.",
        "I'm okay, thanks",
        "I am safe",
        "All good!",
        "I'm doing fine",
        "Yes, don't worry",
        "Everything is fine",
    ],
)
def testClearlySafe(text):
    assert wordsSay(text, "okay") == "safe"


@pytest.mark.parametrize(
    "text",
    ["", "Hmm", "Yeah, I guess", "I think so", "I'm not okay", "No", "She's fine", "Who is this?", "Hello?", "Help me",
     "I'm fine but someone is following me", "Yes, if you say so", "I'm fine, call the police", "Okay", "I was fine"],
)  # fmt: skip
def testNotClearlySafe(text):
    assert wordsSay(text, "okay") != "safe"


@pytest.mark.parametrize(
    "text, asked, meaning",
    [
        ("Yes", "help", "help"),
        ("Yes please, hurry", "help", "help"),
        ("No", "help", "safe"),
        ("What? No.", "help", "safe"),
        ("No, I don't need help", "help", "safe"),
        ("No, call for help", "help", "help"),
        ("No, he won't let me go", "help", "help"),
        ("No", "okay", "help"),
        ("No, I'm fine", "okay", "safe"),
        ("Yes. No.", "okay", "help"),
        ("Someone is following me", "okay", "help"),
        ("Hmm", "okay", None),
        ("Yes", None, None),
        ("I'm fine", None, "safe"),
    ],
)
def testABareYesOrNoMeansWhatWasAsked(text, asked, meaning):
    assert wordsSay(text, asked) == meaning


def testWordsAndModelAgreeOnSafe():
    call = CheckIn(SAFE)
    assert "Goodbye" in call.user("Yes, I'm fine") and call.ends == ["confirmed_safe"]
    assert call.result() == "confirmed_safe"


def testModelAloneCannotConfirmSafe():
    call = CheckIn(*[SAFE] * MAX_TRIES)
    for attempt in range(MAX_TRIES):
        said = call.user("Yeah, I guess")
        assert "Are you okay?" in said or attempt == MAX_TRIES - 1
    assert call.ends == ["uncertain"] and call.result() == "uncertain"


def testWordsAloneCannotConfirmSafe():
    call = CheckIn("")
    call.user("I'm fine")
    assert call.ends == []


def testYesBeforeTheQuestionWasHeardDoesNotCount():
    call = CheckIn(SAFE)
    call.user("Yes?", heard="Hi, it's")
    assert call.ends == []


def testAskingForHelpEndsAsHelpAndPromisesNothing():
    call = CheckIn(HELP)
    said = call.user("No, please get someone")
    assert call.ends == ["help_requested"] and "112" in said and "on the way" not in said


def testDangerWordsAreCheckedAndCanBeTakenBack():
    call = CheckIn(SAFE, SAFE)
    assert "Do you need help?" in call.user("Leave me alone! Sorry, I'm fine", emergency=True)
    call.user("No, I'm fine")
    assert call.ends == ["confirmed_safe"]


@pytest.mark.parametrize("answer", ["Yes", "Um", "What?"])
def testDangerWordsNotTakenBackAreHelp(answer):
    call = CheckIn("", SAFE)
    call.user("Somebody is following me", emergency=True)
    call.user(answer)
    assert call.ends == ["help_requested"]


def testHangingUpAfterDangerWordsIsHelp():
    call = CheckIn()
    call.emergency = True  # heard in a partial transcript; the turn never finished
    assert call.result() == "help_requested"


@pytest.mark.parametrize(
    "reason, result",
    [("client_disconnected", "uncertain"), ("no_response:x", "uncertain"), ("max_duration", "uncertain"),
     ("voicemail", "no_answer"), ("audio_failure:tts", "failed")],
)  # fmt: skip
def testHowTheCallEndedDecidesTheRest(reason, result):
    assert CheckIn().result(reason) == result


def testSomeoneElseIsAskedToPutTheTravellerOn():
    call = CheckIn(NOT_THEM)
    assert "put Asha on" in call.user("This is her friend") and call.ends == []


def testModelFailureIsNeverSilence():
    call = CheckIn(RuntimeError("down"))
    assert "Are you okay?" in call.user("Hello?")


def testModelAloneCannotRaiseTheAlarm():
    call = CheckIn(HELP, SAFE)
    assert "Do you need help?" in call.user("Hmm") and call.ends == []
    call.user("What? No.")
    assert call.ends == ["confirmed_safe"]


@pytest.mark.parametrize("then", ["Yes", "He won't stop the car", None])
def testWhatTheModelNoticedIsNotDropped(then):
    call = CheckIn(HELP, "")
    call.user("The driver won't stop the car")
    if then:
        call.user(then)
    assert call.result() == "help_requested"
