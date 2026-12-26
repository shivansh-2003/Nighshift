"""What the graph keeps for one call (checkpointed by call id) and what each run is given."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, TypedDict

from agent.facts import IncidentFacts

Phase = Literal["greeting", "briefing", "qa", "closing"]
Result = Literal[
    "committed",
    "acknowledged_no_action",
    "declined",
    "not_available",
    "wrong_person",
    "voicemail",
    "no_answer",
    "hung_up_before_briefing",
    "hung_up_after_briefing",
    "cancelled_safe",
    "failed",
]


class CallState(TypedDict, total=False):
    """Plain types only, so any checkpointer can store it. Facts are not here: they come fresh each run."""

    event: dict[str, Any]  # this run's input, see AgentEventFrame
    phase: Phase
    entering: bool  # the node was reached by a hand-off, not by something the contact said
    turns: int  # turns in this phase
    questionHeard: bool  # "Am I speaking with ..." was actually played
    confirmMethod: str | None  # None until confirmed
    sent: list[list[str]]  # briefing [key, text] spoken by the last run
    remaining: list[str]  # briefing keys not fully heard yet (the cursor)
    briefed: bool  # heard at least up to the location, at some point in the call
    repeats: int
    reopened: int
    actionAsked: bool  # spoken; taken back by the router if it was cut off before they heard it
    actionHeard: bool
    action: str | None
    actionDetail: str
    unanswered: list[str]
    lastSaid: str  # the contact's last words, for the call log
    ended: str | None  # Result, set when the bot ends the call


@dataclass(frozen=True)
class CallContext:
    """Given to every run and never checkpointed."""

    facts: IncidentFacts
    model: Any  # a LangChain chat model
    now: datetime
