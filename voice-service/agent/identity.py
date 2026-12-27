"""Who is on the line, judged from their words alone. Pure.

The model decides what to say; this decides whether private details may be shared. Both must agree, because
the model sometimes confirms "I can't hear you" or "this is her husband".

ponytail: English phrase rules. When unsure the answer is None and the question is asked again, which costs seconds.
"""

from __future__ import annotations

import re
from typing import Literal

from agent.facts import IncidentFacts
from audio.logic.text import normalize

Speaker = Literal["contact", "someone_else", "yes"] | None

SAME = {"mom": "mother", "mum": "mother", "mummy": "mother", "mama": "mother", "dad": "father", "daddy": "father",
        "papa": "father", "hubby": "husband", "neighbor": "neighbour"}  # fmt: skip
YES = r"(?:yes|yeah|yep|yup|yah|haan|hi|hello|no no|oh|um|uh) "
I_AM = r"(?:this is|it's|i'm|i am|that's|you're speaking (?:to|with)) "
SHE = r"(?:she|he)"


def whoIsSpeaking(text: str, facts: IncidentFacts) -> Speaker:
    """ "contact": they said so by name, "speaking", or their relationship to the traveller.
    "yes": a bare yes, which only means something right after "Am I speaking with ...?".
    """
    clauses = [c for c in (normalize(part) for part in re.split(r"[.?!,;]+", text)) if c]
    name = re.escape(facts.contactName.lower())
    absent = rf"(?:{SHE}|{name})(?:'s| is| isn't| can't| cannot| went| has| will| doesn't| just| left)\b"

    itsMe = re.compile(
        rf"(?:{YES})*(?:"
        rf"{I_AM}{name}\b(?!'s)"  # this is Priya ...
        rf"|{name} (?:here|speaking|this side)\b"
        rf"|{I_AM}(?:she|he|me|her|him)$"
        rf"|(?:this is |{I_AM})?speaking\b"
        rf"|{SHE}'s speaking$)"
    )
    if any(itsMe.match(c) for c in clauses):
        return "contact"

    role = None
    for clause in clauses:
        said = re.search(rf"\b{I_AM}(?:actually |just )?(?:her|his|their|the|{name}'s) ((?:\w+ ?){{1,2}})", clause)
        said = said or re.search(r"\b(?:her|his|their|the) (\w+) (?:here|speaking)\b", clause)
        if said:
            role = {SAME.get(w, w) for w in said[1].split()}
            break
    related = {SAME.get(w, w) for w in normalize(facts.relationship or "").split()[-1:]}

    refused = any(re.match(r"(?:no|nope|nah|not)\b(?! (?:problem|worries))", c) for c in clauses)
    notHere = rf"\b(?:{absent}|{name}'s|(?:of|no) {name}\b|not here|nobody|no one|wrong (?:number|person))"
    if refused or (role and not role & related) or any(re.search(notHere, c) for c in clauses):
        return "someone_else"
    if role:
        return "contact"
    if any(re.match(rf"(?:{YES})*(?:yes|yeah|yep|yup|yah|haan|correct|that's right|i am$)\b", c) for c in clauses):
        return "yes"
    return None


def justAsked(heard: str, facts: IncidentFacts) -> bool:
    """Was "Am I speaking with ...?" the last thing they heard? They may cut in on the name itself."""
    _, asked, after = "".join(normalize(heard).split()).rpartition("amispeakingwith")
    return bool(asked) and facts.contactName.lower().startswith(after)
