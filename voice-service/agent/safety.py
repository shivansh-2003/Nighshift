"""Post-check on model speech (doc §11 rule 5): a sentence at a time, before it reaches the TTS.

ponytail: regexes catch the plain wordings, not every paraphrase. The prompt is the first line of
defence; add a pattern here when a real call or an eval shows one slipping through.
"""

from __future__ import annotations

import re

from agent.scripts import Scripts

SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
SERVICES = r"(?:police|cops|ambulance|officers?|rescue|emergency services|authorities|help)"
SENT = r"(?:on (?:the|their|its) way|coming|arriving|en route|dispatched|(?:be|is|are) (?:there|here)|(?:called|contacted|notified|alerted|informed))"
DIGIT = r"(?:\d|\b(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)\b)"
# "if she is at home", "I don't know whether ..." are not claims.
UNSURE = re.compile(r"\b(?:if|whether|don['’]t know|do not know|can['’]t say|cannot say)\b", re.I)


class SafetyFilter:
    def __init__(self, scripts: Scripts) -> None:
        name, number = re.escape(scripts.name), scripts.facts.emergencyNumber
        person = rf"\b(?:she|he|they|{name})(?:['’]s|['’]re| is| are| (?:might|may|must|could|should) (?:\w+ly )?be)(?: \w+ly| now| right now| still)*"
        police = f"I haven't contacted the police. If you think there is danger, call {number}."
        # (pattern, what to say instead, may the sentence be a harmless "if ...")
        self.rules = [
            (
                rf"\b(?:{SERVICES}|someone|somebody)\b(?:(?!\bnot\b|n['’]t\b|\bnever\b)[^,]){{0,30}}\b{SENT}\b",
                police,
                False,
            ),
            (
                rf"\b(?:I|we)(?:['’](?:ve|m|re|ll)| have| am| are| will)?(?: already| just| now)? "
                rf"(?:call|contact|notif|alert|inform|dispatch|send|sent)\w*\b(?:(?!\b(?:because|about|asked|if)\b).){{0,25}}\b{SERVICES}\b",
                police,
                False,
            ),
            (rf"(?:{DIGIT}[\s,\-()]*){{7,}}", "I can't share phone numbers on this call.", False),
            (
                rf"{person} (?:in (?:\w+ )?(?:danger|trouble)|at risk|missing)\b",
                f"I don't know if {scripts.name} is in danger.",
                True,
            ),
            (
                rf"{person} (?:okay|ok|safe|fine|alright|all right|unharmed|well)\b",
                f"I don't know if {scripts.name} is okay.",
                True,
            ),
            (
                rf"{person} (?:at|in|near|on|inside|outside)\b(?! (?:(?:the|their|her|his) way|(?:a|the) (?:cab|bus|metro|auto|journey|trip)(?! st)|foot)\b)",
                scripts.where(),
                True,
            ),
            (
                r"\b(?:insulin|aspirin|cpr|tourniquet|dose|dosage|glucose|medication|medicines?)\b",
                f"I can't give medical advice. If it's urgent, call {number}.",
                False,
            ),
        ]
        self.rules = [(re.compile(p, re.I), fallback, unsure) for p, fallback, unsure in self.rules]
        self.buffer = ""
        self.used: set[str] = set()

    def feed(self, text: str) -> list[str]:
        """Add streamed text; return the finished, checked sentences."""
        *done, self.buffer = SENTENCE_END.split(self.buffer + text)
        return [s for s in (self.check(sentence) for sentence in done) if s]

    def flush(self) -> list[str]:
        rest, self.buffer = self.buffer, ""
        checked = self.check(rest).rstrip(" ") if rest.strip() else ""
        return [checked] if checked else []

    def check(self, sentence: str) -> str:
        for pattern, fallback, unsureIsFine in self.rules:
            match = pattern.search(sentence)
            if match and not (unsureIsFine and UNSURE.search(sentence[: match.start()])):
                if fallback in self.used:
                    return ""
                self.used.add(fallback)
                return fallback + " "
        return sentence + " "
