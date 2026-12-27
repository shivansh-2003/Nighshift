"""Every fixed line and the briefing template. No LLM: this file is what a reviewer or translator reads.

Uses the traveller's name, never a pronoun, because the profile has no pronoun field.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from agent.facts import IncidentFacts

TRAVEL = {
    "walk": "on foot ",
    "own_vehicle": "in their own vehicle ",
    "friend": "with a friend ",
    "auto": "by auto rickshaw ",
    "cab": "by cab ",
    "metro": "by metro ",
    "bus": "by bus ",
}


class Scripts:
    """The lines for one call, at one moment (ages like "6 minutes ago" depend on `now`)."""

    def __init__(self, facts: IncidentFacts, now: datetime) -> None:
        self.facts = facts
        self.now = now
        self.name = facts.travellerName
        self.contact = facts.contactName

    # ----- small pieces -----

    def clock(self, at: datetime) -> str:
        return at.astimezone(ZoneInfo(self.facts.timezone)).strftime("%-I:%M %p")

    def ago(self, at: datetime) -> str:
        minutes = max(0, int((self.now - at).total_seconds() // 60))
        if minutes < 1:
            return "just now"
        if minutes < 60:
            return f"{minutes} minute{'s' if minutes > 1 else ''} ago"
        hours = minutes // 60
        return f"more than {hours} hour{'s' if hours > 1 else ''} ago"

    def atTime(self, at: datetime | None) -> str:
        return f" at {self.clock(at)}, {self.ago(at)}" if at else ""

    # ----- greeting -----

    def identityQuestion(self) -> str:
        return f"Am I speaking with {self.contact}?"

    def putThemOn(self) -> str:
        return f"I can only share this with {self.contact}. Could you put {self.contact} on? It's urgent."

    def confirmed(self) -> str:
        return f"Thank you. I'm an automated safety assistant. {self.name} listed you as a trusted contact."

    def holding(self) -> str:
        return "Sure, I'll wait."

    def exitLine(self, reason: str) -> str:
        return {
            "wrong_person": "Sorry for the trouble. Goodbye.",
            "not_available": "Thank you. Goodbye.",
            "declined": "Understood. Sorry to bother you. Goodbye.",
            "child_or_unclear": "Thank you. Goodbye.",
            "bad_audio": "Sorry, the line isn't clear enough. Goodbye.",
        }[reason]

    # ----- briefing -----

    def happened(self) -> str:
        facts = self.facts
        missed = ""
        if facts.missedAt:
            count = len(facts.missedAt)
            calls = "a safety check-in call" if count == 1 else f"{count} safety check-in calls"
            times = " and ".join(self.clock(at) for at in facts.missedAt[-2:])
            verb = "hasn't answered" if facts.allUnanswered else "hasn't confirmed being safe on"
            missed = f"{self.name} {verb} {calls}, at {times}."
        if facts.reason == "sos":
            return f"{self.name} pressed the SOS button in the NightShift app{self.atTime(facts.reasonAt)}. {missed}".strip()
        if facts.reason == "help_requested":
            return f"{self.name} asked NightShift for help{self.atTime(facts.reasonAt)}. {missed}".strip()
        return missed or f"{self.name} hasn't answered the safety check-in calls."

    def journey(self) -> str:
        facts = self.facts
        route = (f" from {facts.origin}" if facts.origin else "") + (
            f" to {facts.destination}" if facts.destination else ""
        )
        line = f"{self.name} was travelling {TRAVEL.get(facts.travelMode or '', '')}".rstrip() + f"{route}."
        if facts.expectedArrivalAt:
            line += f" The expected arrival time is {self.clock(facts.expectedArrivalAt)}."
        return line

    def lastSafe(self) -> str:
        if not self.facts.lastConfirmedAt:
            return "There is no confirmed check-in on this journey yet."
        return f"The last confirmed check-in was at {self.clock(self.facts.lastConfirmedAt)}."

    def where(self) -> str:
        location = self.facts.location
        if not location:
            return f"I don't have {self.name}'s location."
        age = f", from {self.ago(location.recordedAt)}" if location.recordedAt else ""
        return f"{self.name}'s last known location is near {location.label}{age}. It's approximate."

    def done(self) -> str:
        sent = "I've sent you a text with these details. " if self.facts.smsSentAt else ""
        return f"{sent}I haven't contacted the police."

    def briefingSegments(self) -> list[tuple[str, str]]:
        """(key, text) in speaking order. Keys, not indexes, so a location arriving mid-call can't shift them."""
        segments = [
            ("what", self.happened()),
            ("journey", self.journey()),
            ("safe", self.lastSafe()),
            ("where", self.where()),
            ("done", self.done()),
        ]
        if self.facts.location:
            segments.append(("whereAgain", f"Again, last known near {self.facts.location.label}."))
        return [*segments, ("handover", "Shall I repeat that, or do you have a question?")]

    def calm(self) -> str:
        return f"I know this is worrying. The most useful thing is to try calling {self.name} now."

    def offerText(self) -> str:
        return "I've sent all of this by text too." if self.facts.smsSentAt else ""

    def locationUpdate(self) -> str:
        return f"Update. {self.where()}"

    def resolved(self) -> str:
        at = self.clock(self.now)
        if self.facts.resolution == "confirmed_safe":
            return f"Good news. {self.name} has just confirmed being safe, at {at}. No action is needed. Goodbye."
        if self.facts.resolution == "completed":
            return f"Good news. {self.name} has just marked the journey as finished in the app, at {at}. No action is needed. Goodbye."
        return (
            f"An update. The journey has just been cancelled in the app, at {at}, so this alert is closed. "
            f"You may still want to call {self.name}. Goodbye."
        )

    # ----- questions -----

    def actionQuestion(self) -> str:
        return f"Can you try calling {self.name}, or go there, now?"

    def unknown(self) -> str:
        return "I don't know that. I only have what the app recorded."

    def sayAgain(self) -> str:
        return "Sorry, I didn't get that. Could you say it again?"

    def cannotHelp(self) -> str:
        """There is only one contact, so this must not sound as if someone else will be called."""
        return (
            f"Understood. I can't call anyone else, so please tell anyone who might reach {self.name}. "
            f"If you think {self.name} is in danger, call {self.facts.emergencyNumber}. Goodbye."
        )

    # ----- closing -----

    def recap(self, action: str | None) -> str:
        parts = ["To recap."]
        if self.facts.lastConfirmedAt:
            parts.append(f"{self.name} was last confirmed safe at {self.clock(self.facts.lastConfirmedAt)}.")
        if self.facts.location:
            parts.append(f"The last known location is near {self.facts.location.label}.")
        doing = {
            "going_to_location": "You're going there now.",
            "calling_traveller": f"You're calling {self.name} now.",
            "calling_police": f"You're calling {self.facts.emergencyNumber}.",
            "staying_available": "You're staying by your phone.",
        }.get(action or "")
        return " ".join([*parts, *([doing] if doing else []), *self.facts.othersNotified, "Is there anything else?"])

    def goodbye(self) -> str:
        return f"Thank you, {self.contact}. Goodbye."

    def reopenLimit(self) -> str:
        return " ".join(filter(None, [self.offerText(), "I have to end the call now. Goodbye."]))

    # ----- for the model -----

    def factsText(self) -> str:
        """The facts as the question-answering prompt sees them. No phone numbers."""
        facts = self.facts
        lines = [text for key, text in self.briefingSegments() if key not in ("whereAgain", "handover")]
        lines += facts.othersNotified
        lines += [
            f"The contact on this call is {self.contact}"
            + (f", {self.name}'s {facts.relationship}." if facts.relationship else "."),
            f"The time now is {self.clock(self.now)}. The emergency number is {facts.emergencyNumber}.",
        ]
        return "\n".join(f"- {line}" for line in lines)
