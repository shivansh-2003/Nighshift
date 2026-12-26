"""Tool schemas for each agent. Handlers live in the agents; bad arguments are cleaned here."""

from __future__ import annotations

from typing import Any

ACTIONS = ("going_to_location", "calling_traveller", "calling_police", "staying_available", "other")
# Only these count as someone acting on the alert.
COMMITMENTS = ("going_to_location", "calling_traveller", "calling_police")
CONFIRM_METHODS = ("name", "relationship", "self_identified")
# mark_failed reason -> call result
FAILURES = {
    "wrong_person": "wrong_person",
    "not_available": "not_available",
    "declined": "declined",
    "child_or_unclear": "not_available",
    "bad_audio": "not_available",
}
MAX_HOLD_S = 60
DEFAULT_HOLD_S = 30


def tool(name: str, description: str, **properties: dict[str, Any]) -> dict[str, Any]:
    parameters = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


CONFIRM_CONTACT = tool(
    "confirm_contact",
    "The person clearly confirmed they are the contact: yes to the question, their name, or their relationship to the traveller.",
    method={"type": "string", "enum": list(CONFIRM_METHODS)},
)
MARK_FAILED = tool(
    "mark_failed",
    "End the call because the right person can't be reached or won't talk.",
    reason={"type": "string", "enum": list(FAILURES)},
)
HOLD = tool(
    "hold",
    "They asked you to wait, or are fetching someone.",
    seconds={
        "type": "integer",
        "description": f"How long to wait, 30 unless they say otherwise, at most {MAX_HOLD_S}.",
    },
)
RECORD_ACTION = tool(
    "record_contact_action",
    "They said what they themselves will do now to help: 'I'll call her', 'I'm going there'. "
    "Never for a question or a request to you, such as 'put me through' or 'can you call her'.",
    action={"type": "string", "enum": list(ACTIONS)},
    detail={"type": "string", "description": "Their plan in a few words, or empty."},
)
NEXT_CONTACT = tool(
    "request_next_contact",
    "They can't or won't help, or asked you to try someone else.",
    reason={"type": "string", "enum": ["cannot_help", "asked_to_try_someone_else"]},
    detail={"type": "string", "description": "Who they suggested, or empty."},
)
FINISH_QUESTIONS = tool("finish_questions", "They have no more questions and did not say what they will do.")
REPEAT_BRIEFING = tool("repeat_briefing", "They want the whole message again, including yes to 'Shall I repeat that?'.")
END_CALL = tool("end_call", "They have nothing more to say, agreed with the recap, or said goodbye.")
REOPEN_QUESTIONS = tool("reopen_questions", "They have another question, or say 'wait' or 'one more thing'.")


def holdSeconds(args: dict[str, Any]) -> int:
    try:
        return max(5, min(int(args.get("seconds") or DEFAULT_HOLD_S), MAX_HOLD_S))
    except (TypeError, ValueError):
        return DEFAULT_HOLD_S


def oneOf(value: Any, allowed: Any, default: str) -> str:
    return value if value in allowed else default
