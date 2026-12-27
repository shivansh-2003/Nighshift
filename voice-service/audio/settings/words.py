"""Default word and phrase lists. English only."""

from __future__ import annotations

# Sounds people make to show they're listening. They don't stop the agent mid-sentence.
# "yes", "no", "stop", "wait" are left out on purpose (from bot.py).
DEFAULT_BACKCHANNELS: frozenset[str] = frozenset(
    "ah cool er gotcha great hmm mhm mm mmhmm mmm nice oh ok okay right sure uh uhhuh um yeah yep".split()
)


# Phrases that mean the caller may be in danger. They always interrupt the bot, set
# the emergency flag, and are reported to the agent at once (no end-of-turn wait).
DEFAULT_EMERGENCY_PHRASES: tuple[str, ...] = (
    "help",
    "help me",
    "sos",
    "emergency",
    "i'm not safe",
    "i am not safe",
    "not safe",
    "i don't feel safe",
    "i do not feel safe",
    "danger",
    "i'm in danger",
    "someone is following me",
    "somebody is following me",
    "being followed",
    "call the police",
    "call police",
    "call my contact",
    "call for help",
    "get help",
    "save me",
    "let me go",
    "leave me alone",
    "get away from me",
    "i'm scared",
    "i am scared",
    "he's hurting me",
    "she's hurting me",
    "they're hurting me",
)


# Words that always cut the bot off, but are not an emergency on their own.
DEFAULT_INTERRUPT_PHRASES: tuple[str, ...] = (
    "stop",
    "wait",
    "hold on",
    "hang on",
    "shut up",
    "quiet",
    "no",
)


# First things a voicemail greeting or carrier message says.
DEFAULT_VOICEMAIL_PHRASES: tuple[str, ...] = (
    "leave a message",
    "leave your message",
    "after the tone",
    "after the beep",
    "at the tone",
    "record your message",
    "not available",
    "unavailable",
    "can't take your call",
    "cannot take your call",
    "can't come to the phone",
    "you've reached",
    "you have reached",
    "voicemail",
    "voice mail",
    "mailbox",
    "the number you have dialed",
    "the number you have called",
    "the person you are calling",
    "is not reachable",
    "switched off",
    "please try again later",
    "not in service",
)


# What someone says when the call reached the wrong person.
DEFAULT_WRONG_PERSON_PHRASES: tuple[str, ...] = (
    "wrong number",
    "you have the wrong",
    "you've got the wrong",
    "no one by that name",
    "nobody by that name",
    "no one here by that name",
    "there's no",
    "doesn't live here",
    "does not live here",
    "i don't know who that is",
    "i don't know anyone",
    "who are you looking for",
    "who is this for",
)


# When we ring a contact, a relative saying "she's not available" is a person to talk to, not a machine.
_PEOPLE_SAY_THESE = (
    "not available",
    "unavailable",
    "can't take your call",
    "cannot take your call",
    "can't come to the phone",
    "switched off",
    "please try again later",
)
MACHINE_ONLY_VOICEMAIL_PHRASES = tuple(p for p in DEFAULT_VOICEMAIL_PHRASES if p not in _PEOPLE_SAY_THESE)
