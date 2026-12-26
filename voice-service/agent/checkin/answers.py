"""What did the traveller mean, judged from their words alone. Pure, and no model.

"safe" needs every word to be known and harmless. One unknown word ("Yes, my driver is acting weird") makes the
answer unclear, so it is asked again. That costs seconds; a wrong "safe" could cost much more.

ponytail: English word lists. Add to CHAT when real calls show harmless answers being asked again.
"""

from __future__ import annotations

import re
from typing import Literal

from agent.graph import compact
from audio.logic.emergency import find_phrase, match_emergency
from audio.logic.text import normalize
from audio.settings.words import DEFAULT_EMERGENCY_PHRASES

Question = Literal["okay", "help"]
Meaning = Literal["safe", "help", "worry"]  # help: alert now. worry: ask if they need help
ASK_OKAY = "Are you okay?"
ASK_HELP = "Do you need help?"

FINE = r"(?:okay|ok|fine|good|great|safe|alright|all right|well)"
HOW = r"(?:all|doing|feeling|still|very|really|totally|completely|absolutely|perfectly|pretty|quite)"
AM = r"(?:i'm|i am|we're|we are)"
RIDE = r"(?:cab|car|taxi|auto|rickshaw|bus|metro|train)"

# Every kind of harmless phrase, tried in this order at each word.
PHRASES = {
    "reassure": r"(?:please )?don't worry|no worries|no problems?|no issues|nothing(?:'s| is) wrong"
    r"|no thanks|no thank you|(?:i )?don't need (?:any |your )?help|no help needed",
    "bad": rf"(?:{AM} )?not (?:{HOW} )*{FINE}|{AM} not$",
    "fine": rf"{AM} (?:{HOW} )*{FINE}|(?:it's )?(?:{HOW} )+{FINE}"
    rf"|(?:all's|everything's|everything is) (?:{HOW} )*{FINE}",
    "hello": r"hello|hi|hey|good (?:morning|afternoon|evening)",
    "chat": r"(?:thanks|thank you)(?: (?:so|very) much)?(?: for (?:asking|calling|checking)(?: in)?)?"
    r"|sorry|bye|goodbye|good night|oh|um|uh|now|sir|ma'am|madam"
    rf"|(?:{AM} )?(?:(?:still|now|just|nearly|almost|already) )*"
    rf"(?:home|at home|there|here|walking|driving|travelling|traveling"
    rf"|on (?:my|the) way(?: home)?|(?:in|on) (?:the|a|my) {RIDE})"
    r"|(?:i've |i )?(?:just )?(?:reached|arrived)(?: home)?",
    "yes": r"(?:yes|yeah|yep|yup|yah|haan)(?: (?:i am|we are))?|i am|we are",
    "no": r"no|nope|nah",
    "okay": r"okay|ok|fine|good|great|safe|alright|all right",
}
PHRASE = re.compile("|".join(f"(?P<{kind}>(?:{words})(?= |$))" for kind, words in PHRASES.items()))
REASSURING = re.compile(rf"\b(?:{PHRASES['reassure']})\b")

# Plain requests. Everything else in DEFAULT_EMERGENCY_PHRASES and WORRY is checked with a question first.
CRIES = ("help me", "need help", "need some help", "need your help", "please help", "get help", "send help",
         "call for help", "save me", "sos", "call my contact", "need a doctor", "call a doctor", "need an ambulance",
         "call an ambulance", "send an ambulance", "need the police", "need police", "call the police", "call police",
         "send the police", "send police")  # fmt: skip
CRY = re.compile(r"help(?: (?:help|please))*")
WORRY = re.compile(
    rf"\bnot (?:{HOW} )*{FINE}\b|\bnot really\b|\b(?:won't|not|didn't) (?:stop|stopping|let|letting)\b|"
    r"\b(?:wrong|different) (?:way|turn|car|cab|taxi|road|route)\b|"
    r"\bplease come\b|\bcome (?:fast|quick|quickly)\b|\b(?:police|ambulance|doctor|hospital|breathe|breathing)\b|"
    r"\b(?:scared|afraid|frightened|terrified|nervous|worried|hurt\w*|injur\w*|bleed\w*|accident|crash\w*|lost|stuck|"
    r"stranded|trapped|attack\w*|robbed|stole\w*|threat\w*|follow\w*|chas(?:ed|ing)|drunk|weird|strange|creepy|unsafe|"
    r"danger\w*|trouble|problems?|sick|unwell|faint\w*|dizzy|kidnap\w*|knife|gun)\b"
)

HOLD_ON = re.compile(
    r"\b(?:hold on|hang on|wait|(?:one|a|just a) (?:second|sec|minute|moment)|call (?:me )?(?:back|later))\b"
)
ASKING = re.compile(r"\b(?:who|who's|what|what's|why|is this|are you)\b")


def kindsIn(text: str) -> set[str]:
    """The kinds of phrase heard, and "unknown" if there was anything else."""
    kinds = set()
    text = re.sub(r"^\s*(?:what|pardon|huh)[?.!,]+", "", text, flags=re.I)  # "What? No."
    for clause in filter(None, (normalize(part) for part in re.split(r"[.?!,;]+", text))):
        at = 0
        while at < len(clause):
            if not (phrase := PHRASE.match(clause, at)):
                kinds.add("unknown")  # and what follows it could mean anything: "he said yes"
                break
            kinds.add(phrase.lastgroup)
            at = phrase.end() + 1
    return kinds


def wordsSay(text: str, asked: Question | None) -> Meaning | None:
    """A bare "yes", "no" or "fine" only counts as the answer to the question they last heard."""
    said, kinds = normalize(text), kindsIn(text)
    clear = "unknown" not in kinds
    if find_phrase(said, CRIES) or CRY.fullmatch(said):
        return "help"
    if clear and "bad" in kinds and not kinds & {"fine", "yes"}:
        return "help"
    rest = REASSURING.sub("", said)
    if match_emergency(rest, DEFAULT_EMERGENCY_PHRASES, is_final=True) or WORRY.search(rest) or "bad" in kinds:
        return "worry"

    answered = clear and not text.rstrip().endswith("?")
    if answered and "fine" in kinds:
        return "safe"
    if asked == "help":
        if "yes" in kinds:
            return "help"
        return "safe" if answered and kinds & {"no", "reassure"} else None
    if asked == "okay":
        if "no" in kinds:
            return "help" if answered and not kinds & {"yes", "reassure"} else "worry"
        if answered and kinds & {"yes", "okay"} and "hello" not in kinds:  # "Hello, yes" is how phones are answered
            return "safe"
    return None


def someoneElse(text: str, name: str) -> bool:
    """ "This is her friend", "She's asleep", "Asha left her phone": not the traveller."""
    said, name = normalize(text), re.escape(name.lower())
    they = rf"(?:she|he|{name})"
    return bool(
        re.search(
            rf"\b(?:this is|i'm|i am) (?:actually |just )?(?:her|his|their|{name}'s) \w+"
            rf"|\b{they}(?:'s| is) (?:\w+ )?(?:asleep|sleeping|resting|busy|driving|working|away|out|eating|not here"
            rf"|unavailable|not available|in the \w+|{FINE})\b"
            rf"|\b{they} (?:isn't (?:here|available)|can't (?:talk|speak|come)|left (?:her|his|the) phone)\b"
            rf"|\bwrong number\b|\bnot {name}\b|\bno {name}\b",
            said,
        )
    )


def questionHeard(heard: str) -> Question | None:
    """The question they are answering: the very last thing played to them, and played in full."""
    played = compact(heard)
    if played.endswith(compact(ASK_HELP)):
        return "help"
    return "okay" if played.endswith(compact(ASK_OKAY)) else None
