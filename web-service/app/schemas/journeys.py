"""Journeys, drafts, check-ins, events, proposals and SOS."""

import uuid
from datetime import datetime

from pydantic import AwareDatetime, BaseModel, Field

from app.domain.nlu_types import JourneyChange, JourneyDraft
from app.models import (
    Actor,
    ChangeStatus,
    CheckInStatus,
    JourneyStatus,
    Provenance,
    Via,
)
from app.schemas.base import ORM
from app.schemas.contacts import Contact


class Journey(ORM):
    id: uuid.UUID
    status: JourneyStatus
    version: int
    origin_label: str | None
    destination_label: str | None
    start_at: datetime | None
    expected_duration_min: int | None
    expected_arrival_at: datetime | None
    checkin_interval_min: int | None
    checkin_count: int | None
    retry_attempts: int | None
    retry_gap_min: int | None
    escalation_contact_id: uuid.UUID | None
    share_location: bool | None
    last_location: dict | None  # lat, lng, accuracy_m, recorded_at, and maybe label
    travel_mode: str | None
    instructions: str | None
    created_via: Via
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    escalated_at: datetime | None
    created_at: datetime


class JourneySummary(Journey):
    next_checkin_at: datetime | None = None


class CheckIn(ORM):
    id: uuid.UUID
    seq: int
    due_at: datetime
    status: CheckInStatus
    attempt: int
    outcome_at: datetime | None


class Event(ORM):
    id: uuid.UUID
    occurred_at: datetime
    kind: str
    provenance: Provenance
    actor: Actor
    summary: str
    data: dict
    journey_version: int


class Proposal(ORM):
    id: uuid.UUID
    status: ChangeStatus
    source: Via
    changes: list[JourneyChange]
    base_version: int
    proposed_at: datetime
    utterance: str | None


class Draft(BaseModel):
    journey: Journey
    missing_fields: list[str]
    defaults_applied: dict
    checkin_preview: list[datetime]


class DraftPatch(JourneyDraft):
    base_version: int | None = None


class JourneyDetail(BaseModel):
    journey: Journey
    next_checkin_at: datetime | None
    escalation_contact: Contact | None
    checkins: list[CheckIn]
    events: list[Event]
    proposal: Proposal | None


class Page(BaseModel):
    items: list[JourneySummary]
    next_cursor: str | None


class Versioned(BaseModel):
    base_version: int | None = None


class ChangeRequest(Versioned):
    changes: list[JourneyChange] = Field(min_length=1, max_length=10)
    utterance: str | None = Field(None, max_length=2000)


class ChangeResult(BaseModel):
    applied_now: list[JourneyChange]
    proposal: Proposal | None
    journey: Journey


class CancelRequest(Versioned):
    reason: str | None = Field(None, max_length=500)


class Position(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy_m: float = Field(ge=0, le=100_000)
    captured_at: AwareDatetime


class LocationSaved(BaseModel):
    saved: bool


class SosRequest(BaseModel):
    note: str | None = Field(None, max_length=500)


class SosResult(BaseModel):
    recorded: bool
    message: str
