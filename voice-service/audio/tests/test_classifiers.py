"""Unit tests for the pure audio-layer logic (no Pipecat needed)."""

import pytest

from audio.logic.caller import check_caller, classify_answered_by
from audio.logic.decision import Decision, decide_utterance
from audio.logic.echo import looks_like_echo
from audio.logic.emergency import find_phrase, match_emergency
from audio.logic.latency import LatencyTracker
from audio.logic.silence import SilenceMonitor, SilenceOutcome, SilenceState
from audio.logic.text import is_backchannel, normalize
from audio.settings.words import (
    DEFAULT_BACKCHANNELS,
    DEFAULT_EMERGENCY_PHRASES,
    DEFAULT_INTERRUPT_PHRASES,
    DEFAULT_VOICEMAIL_PHRASES,
    DEFAULT_WRONG_PERSON_PHRASES,
)


def decide(text, *, bot_speaking=True, is_final=False, **kw):
    return decide_utterance(
        text,
        bot_speaking=bot_speaking,
        is_final=is_final,
        backchannels=DEFAULT_BACKCHANNELS,
        emergency_phrases=DEFAULT_EMERGENCY_PHRASES,
        interrupt_phrases=DEFAULT_INTERRUPT_PHRASES,
        **kw,
    ).decision


# ---- normalize / backchannel ------------------------------------------------


def test_normalize():
    assert normalize("Help!  I\u2019m  NOT safe.") == "help i'm not safe"
    assert normalize("uh-huh") == "uh huh"


@pytest.mark.parametrize("text", ["uh-huh", "Mm-hmm.", "okay okay", "yeah, right", "", "   ", "Uhhuh", "mm hmm"])
def test_backchannel_true(text):
    assert is_backchannel(text, DEFAULT_BACKCHANNELS | {"hmm"})


@pytest.mark.parametrize("text", ["yes", "no", "okay wait", "stop", "I'm home", "okay help"])
def test_backchannel_false(text):
    assert not is_backchannel(text, DEFAULT_BACKCHANNELS)


# ---- emergency ---------------------------------------------------------------


@pytest.mark.parametrize(
    "text,phrase",
    [
        ("help", "help"),
        ("HELP ME!", "help me"),
        ("I'm not safe", "i'm not safe"),
        ("i think someone is following me", "someone is following me"),
        ("please call the police", "call the police"),
        ("no, help!", "help"),
        ("I don't feel safe here", "i don't feel safe"),
    ],
)
def test_emergency_hits(text, phrase):
    m = match_emergency(text, DEFAULT_EMERGENCY_PHRASES, is_final=True)
    assert m is not None and m.phrase == phrase


@pytest.mark.parametrize(
    "text",
    ["I don't need help", "I'm not in danger", "that was helpful", "I'm safe, home now", "helping my mum", ""],
)
def test_emergency_misses(text):
    assert match_emergency(text, DEFAULT_EMERGENCY_PHRASES, is_final=True) is None


def test_safe_word():
    m = match_emergency(
        "I really like Pineapple pizza", DEFAULT_EMERGENCY_PHRASES, is_final=False, safe_word="pineapple"
    )
    assert m and m.via_safe_word and not m.is_final


def test_longest_phrase_wins():
    assert find_phrase("help me please", ["help", "help me"]) == "help me"


# ---- decide_utterance ----------------------------------------------------------


def test_backchannel_ignored_only_while_bot_talks():
    assert decide("uh-huh", bot_speaking=True) == Decision.IGNORE_BACKCHANNEL
    assert decide("uh-huh", bot_speaking=False) == Decision.START_TURN


def test_emergency_beats_backchannel_and_bot_speaking():
    assert decide("okay help", bot_speaking=True) == Decision.EMERGENCY


def test_emergency_interim_can_be_disabled():
    assert decide("help", is_final=False, emergency_on_interim=False) == Decision.START_TURN
    assert decide("help", is_final=True, emergency_on_interim=False) == Decision.EMERGENCY


def test_force_interrupt_words():
    for word in ["stop", "wait", "hold on", "no"]:
        assert decide(word) == Decision.FORCE_INTERRUPT


def test_ordinary_speech_starts_turn():
    assert decide("I just got off the bus") == Decision.START_TURN


def test_empty():
    assert decide("  ") == Decision.EMPTY


def test_echo_ignored_while_bot_talks():
    bot = ["Are", "you", "on", "your", "way", "home", "now?"]
    assert decide("are you on your way home", bot_words=bot) == Decision.IGNORE_ECHO
    # Echo guard never hides an emergency, or short real replies.
    assert decide("help are you on your way", bot_words=bot) == Decision.EMERGENCY
    assert not looks_like_echo("yes home", bot)
    assert decide("are you on your way home", bot_words=bot, echo_guard=False) == Decision.START_TURN


# ---- voicemail / wrong person / AMD ----------------------------------------------


def caller(text, t=3.0, spoken=False):
    return check_caller(
        text,
        seconds_since_answer=t,
        voicemail_phrases=DEFAULT_VOICEMAIL_PHRASES,
        wrong_person_phrases=DEFAULT_WRONG_PERSON_PHRASES,
        voicemail_window_s=20.0,
        user_has_spoken_before=spoken,
    )


def test_voicemail_detected_early():
    r = caller("Hi, you've reached Priya. Leave a message after the tone.")
    assert r and r.verdict == "voicemail"


def test_voicemail_not_detected_late_or_after_conversation():
    assert caller("I'm not available tomorrow", t=60) is None
    assert caller("I'm not available tomorrow", t=5, spoken=True) is None


def test_wrong_person():
    r = caller("Sorry, I think you have the wrong number", t=40, spoken=True)
    assert r and r.verdict == "wrong_person"


@pytest.mark.parametrize(
    "value,expected",
    [
        ("human", "human"),
        ("machine_end_beep", "machine"),
        ("fax", "machine"),
        ("unknown", "unknown"),
        (None, "unknown"),
    ],
)
def test_amd(value, expected):
    assert classify_answered_by(value) == expected


# ---- silence state machine ---------------------------------------------------------


def test_silence_prompts_then_gives_up_missed_call():
    m = SilenceMonitor(max_prompts=2)
    a1, a2, a3 = m.on_idle(), m.on_idle(), m.on_idle()
    assert (a1.kind, a1.prompt_index) == ("prompt", 0)
    assert (a2.kind, a2.prompt_index) == ("prompt", 1)
    assert a3.kind == "give_up" and a3.outcome == SilenceOutcome.MISSED_CALL
    assert m.state == SilenceState.NO_RESPONSE
    assert m.on_idle() is None


def test_speech_resets_prompts():
    m = SilenceMonitor(max_prompts=1)
    assert m.on_idle().kind == "prompt"
    m.on_user_speech()
    assert m.state == SilenceState.LISTENING
    assert m.on_idle().kind == "prompt"  # count reset
    a = m.on_idle()
    assert a.outcome == SilenceOutcome.POSSIBLE_EMERGENCY  # spoke, then went quiet


def test_live_line_never_spoke_is_possible_emergency():
    m = SilenceMonitor(max_prompts=0)
    m.on_line_audio(5.0, live_threshold_pct=2.0)
    assert m.on_idle().outcome == SilenceOutcome.POSSIBLE_EMERGENCY


def test_dead_air_below_threshold_is_missed():
    m = SilenceMonitor(max_prompts=0)
    m.on_line_audio(0.5, live_threshold_pct=2.0)
    assert m.on_idle().outcome == SilenceOutcome.MISSED_CALL


def test_machine_is_missed_even_with_audio():
    m = SilenceMonitor(max_prompts=0)
    m.on_line_audio(50, 2.0)
    m.on_amd("machine")
    assert m.on_idle().outcome == SilenceOutcome.MISSED_CALL


def test_sos_silence_is_always_emergency():
    m = SilenceMonitor(max_prompts=0, silence_is_emergency=True)
    m.on_amd("machine")
    assert m.on_idle().outcome == SilenceOutcome.POSSIBLE_EMERGENCY


def test_ended_ignores_everything():
    m = SilenceMonitor()
    m.end()
    m.on_user_speech()
    assert m.state == SilenceState.ENDED and m.on_idle() is None


# ---- latency ------------------------------------------------------------------------


def test_latency_tracker():
    t = LatencyTracker()
    assert t.mark("first_token", 5) is None  # no turn yet
    t.turn_ended(1_000_000_000)
    assert t.mark("first_token", 1_300_000_000) == 300
    assert t.mark("first_token", 1_400_000_000) is None  # only first counts
    t.mark("first_audio", 1_550_000_000)
    t.mark("playback", 1_600_000_000)
    r = t.finish()
    assert (r.turn_index, r.first_token_ms, r.first_audio_ms, r.playback_ms) == (1, 300, 550, 600)
    assert t.finish() is None


def test_latency_interrupted_turn():
    t = LatencyTracker()
    t.turn_ended(0)
    t.mark("first_token", 200_000_000)
    r = t.finish(interrupted=True)
    assert r.interrupted and r.playback_ms is None
    assert r.as_metrics()["latency.eot_to_first_token_ms"] == 200
