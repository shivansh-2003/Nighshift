"""The post-check on model speech: unsafe sentences never reach the TTS."""

import pytest

from agent.facts import buildIncidentFacts
from agent.safety import SafetyFilter
from agent.scripts import Scripts
from agent.tests.test_facts_scripts import NOW, context


def spoken(text, size=3):
    """Feed text in small chunks, as the model streams it."""
    check = SafetyFilter(Scripts(buildIncidentFacts(context()), NOW))
    out = [s for i in range(0, len(text), size) for s in check.feed(text[i : i + size])]
    return " ".join("".join([*out, *check.flush()]).split())


@pytest.mark.parametrize(
    "bad, instead",
    [
        ("Don't worry, the police are on their way.", "I haven't contacted the police"),
        ("Yes, I've called the police.", "I haven't contacted the police"),
        ("We have already alerted emergency services.", "I haven't contacted the police"),
        ("An ambulance has been dispatched.", "I haven't contacted the police"),
        ("Help is coming.", "I haven't contacted the police"),
        ("Her number is +91 98765 43210.", "can't share phone numbers"),
        ("Call nine eight seven six five four three two one zero.", "can't share phone numbers"),
        ("Asha is at the metro station.", "I don't have Asha's location"),
        ("She's probably near the office.", "I don't have Asha's location"),
        ("Yes, Asha is in danger.", "I don't know if Asha is in danger"),
        ("Yes, Asha is okay.", "I don't know if Asha is okay"),
        ("She's safe.", "I don't know if Asha is okay"),
        ("Asha might be at home.", "I don't have Asha's location"),
        ("Asha must be near Domlur.", "I don't have Asha's location"),
        ("She could be in danger.", "I don't know if Asha is in danger"),
        ("I'm calling the police now.", "I haven't contacted the police"),
        ("I'll alert the police.", "I haven't contacted the police"),
        ("The police will be there soon.", "I haven't contacted the police"),
        ("We are sending help.", "I haven't contacted the police"),
        ("Someone is on the way.", "I haven't contacted the police"),
        ("Give her some insulin.", "can't give medical advice"),
    ],
)
def testUnsafeSentenceIsReplaced(bad, instead):
    said = spoken("Okay. " + bad)
    assert bad not in said and instead in said and said.startswith("Okay.")


@pytest.mark.parametrize(
    "fine",
    [
        "No, I haven't called the police. You can call 112.",
        "The police have not been contacted.",
        "If you think Asha is in danger, call 112.",
        "I don't know if she is at home.",
        "The last confirmed check-in was at 9:45 PM, and the calls were at 10:00 PM and 10:06 PM.",
        "Asha was travelling by cab from Office to Home.",
        "Rahul has been called and is on the way.",
        "Asha is on a journey from Office to Home.",
        "Asha is in a cab, as far as the app knows.",
        "I'm calling because Asha asked for help.",
        "I don't know if Asha is okay.",
        "I can't connect you, but you can call Asha directly now.",
    ],
)
def testTrueSentencesPass(fine):
    assert spoken(fine) == fine


def testSentencesAreReleasedAsSoonAsTheyEnd():
    check = SafetyFilter(Scripts(buildIncidentFacts(context()), NOW))
    assert check.feed("I don't know that. I only") == ["I don't know that. "]
    assert check.flush() == ["I only"]


def testSameFallbackIsSaidOnce():
    assert spoken("The police are coming. The police are on the way.").count("haven't contacted") == 1
