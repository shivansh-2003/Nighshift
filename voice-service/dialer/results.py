"""What Twilio and the agent saw, turned into the one result we record. Pure: `dial` is the Redis record."""

from __future__ import annotations

from collections.abc import Mapping

from audio.logic.caller import classify_answered_by


def unanswered(dial: Mapping[str, str]) -> bool:
    return dial.get("twilio_status") in ("no-answer", "busy")


def machine(dial: Mapping[str, str]) -> bool:
    return classify_answered_by(dial.get("answered_by")) == "machine"


def checkInOutcome(dial: Mapping[str, str]) -> str:
    if dial.get("agent_result"):
        return dial["agent_result"]
    if machine(dial) or unanswered(dial):
        return "no_answer"
    if dial.get("twilio_status") == "failed" and dial.get("sip_code") == "404":
        return "unreachable"
    if dial.get("twilio_status") == "completed" and dial.get("streamed"):
        return "uncertain"
    return "failed"


def contactResult(dial: Mapping[str, str]) -> str:
    if dial.get("agent_result"):
        return dial["agent_result"]
    if machine(dial):
        return "voicemail"
    return "no_answer" if unanswered(dial) else "failed"
