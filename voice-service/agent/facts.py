"""Builds IncidentFacts from call-context. Pure: no I/O, nothing guessed, a missing field stays None."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

Reason = Literal["missed_checkins", "help_requested", "sos"]
Resolution = Literal["confirmed_safe", "completed", "cancelled"]

MISSED = {"no_answer", "unreachable", "failed", "uncertain"}


@dataclass(frozen=True)
class Location:
    label: str
    recordedAt: datetime | None


@dataclass(frozen=True)
class IncidentFacts:
    journeyId: str
    travellerName: str
    contactName: str
    contactFullName: str
    relationship: str | None
    timezone: str
    reason: Reason
    reasonAt: datetime | None
    missedAt: tuple[datetime, ...]
    allUnanswered: bool  # every missed check-in simply rang out (not "uncertain" or "failed")
    origin: str | None
    destination: str | None
    travelMode: str | None
    expectedArrivalAt: datetime | None
    lastConfirmedAt: datetime | None
    location: Location | None
    smsSentAt: datetime | None
    othersNotified: tuple[str, ...]  # full sentences, e.g. "Rahul has been called and is on the way."
    resolution: Resolution | None  # the app says the alert is over
    emergencyNumber: str = "112"


def parseTime(value: str | datetime | None) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def buildIncidentFacts(
    callContext: Mapping[str, Any],
    *,
    reason: Reason | None = None,
    reasonAt: str | datetime | None = None,
    smsSentAt: str | datetime | None = None,
    othersNotified: tuple[str, ...] = (),
) -> IncidentFacts:
    """The keyword arguments are what escalation execution knows and call-context doesn't."""
    traveller, contact = callContext["traveller"], callContext["escalation_contact"]
    missed = [c for c in callContext.get("checkins", ()) if c["status"] in MISSED]
    missedAt = tuple(parseTime(c["due_at"]) for c in missed)
    helpAt = [
        parseTime(e["occurred_at"]) for e in callContext.get("recent_events", ()) if e["kind"] == "help_requested"
    ]

    reason = reason or ("help_requested" if helpAt else "missed_checkins")
    triggers = missedAt if reason == "missed_checkins" else helpAt
    triggeredAt = parseTime(reasonAt) or max(triggers, default=None)
    lastConfirmedAt = parseTime(callContext.get("last_confirmed_checkin_at"))

    resolution = callContext["status"] if callContext["status"] in ("completed", "cancelled") else None
    if not resolution and triggeredAt and lastConfirmedAt and lastConfirmedAt > triggeredAt:
        resolution = "confirmed_safe"

    # Iteration 4: call-context sends no location yet. Coordinates alone can't be spoken, so a label is needed.
    place = callContext.get("last_location") if callContext.get("share_location") else None
    location = Location(place["label"], parseTime(place.get("recorded_at"))) if place and place.get("label") else None

    return IncidentFacts(
        journeyId=callContext["journey_id"],
        travellerName=traveller["name"].split()[0],
        contactName=contact["name"].split()[0],
        contactFullName=contact["name"],
        relationship=contact.get("relationship"),
        timezone=traveller["timezone"],
        reason=reason,
        reasonAt=triggeredAt,
        missedAt=missedAt,
        allUnanswered=all(c["status"] in ("no_answer", "unreachable") for c in missed),
        origin=callContext.get("origin_label"),
        destination=callContext.get("destination_label"),
        travelMode=callContext.get("travel_mode"),
        expectedArrivalAt=parseTime(callContext.get("expected_arrival_at")),
        lastConfirmedAt=lastConfirmedAt,
        location=location,
        smsSentAt=parseTime(smsSentAt),
        othersNotified=tuple(othersNotified),
        resolution=resolution,
    )
