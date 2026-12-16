"""Request and response models for the HTTP API. Domain input types live in app/domain/nlu_types.py."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field

from app.domain.nlu_types import JourneyChange, JourneyDraft
from app.models import (
    Actor,
    ChangeStatus,
    CheckInStatus,
    ConsentStatus,
    EscalationPreference,
    JourneyStatus,
    LocationSharing,
    Provenance,
    Via,
    VoicePurpose,
)

# Languages the voice stack supports (app/voice/services.py). Anything else would silently get English.
Lang = Literal["en", "hi"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- auth and profile ---


class SignUp(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)
    timezone: str | None = None


class SignIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


Channel = Literal["sms", "voice_call"]


class Profile(ORM):
    id: uuid.UUID
    email: str
    display_name: str
    phone_e164: str | None
    phone_verified_at: datetime | None
    timezone: str
    preferred_language: str
    location_sharing_default: LocationSharing
    notification_channels: list[Channel]
    escalation_preference: EscalationPreference


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(None, min_length=1, max_length=100)
    phone_e164: str | None = Field(None, max_length=32)
    timezone: str | None = None
    preferred_language: Lang | None = None
    location_sharing_default: LocationSharing | None = None
    notification_channels: list[Channel] | None = Field(None, min_length=1)
    escalation_preference: EscalationPreference | None = None


class Defaults(ORM):
    checkin_interval_min: int = Field(ge=5, le=120)
    checkin_count: int = Field(ge=1, le=12)
    retry_attempts: int = Field(ge=0, le=5)
    retry_gap_min: int = Field(ge=1, le=30)
    default_contact_id: uuid.UUID | None
    share_location: bool


# --- contacts ---


class ContactIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    phone_e164: str = Field(max_length=32)
    relationship: str | None = Field(None, max_length=50)
    aliases: list[str] = Field(default_factory=list, max_length=10)
    preferred_language: Lang | None = None
    priority: int = 0


class ContactUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    phone_e164: str | None = Field(None, max_length=32)
    relationship: str | None = Field(None, max_length=50)
    aliases: list[str] | None = Field(None, max_length=10)
    preferred_language: Lang | None = None
    priority: int | None = None


class Contact(ORM):
    id: uuid.UUID
    name: str
    phone_e164: str
    relationship: str | None
    aliases: list[str]
    preferred_language: str | None
    priority: int
    consent_status: ConsentStatus | None
    deleted_at: datetime | None


# --- journeys ---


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


class SosRequest(BaseModel):
    note: str | None = Field(None, max_length=500)


class SosResult(BaseModel):
    recorded: bool
    message: str


# --- voice ---


class VoiceSessionRequest(BaseModel):
    purpose: VoicePurpose
    journey_id: uuid.UUID | None = None


class VoiceSession(BaseModel):
    ws_url: str
    token: str
    expires_at: datetime


# --- internal API ---


class ClaimRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=100)
    lease_sec: int = Field(60, ge=10, le=900)


class StartedRequest(BaseModel):
    call_sid: str = Field(min_length=1, max_length=100)


class OutcomeRequest(BaseModel):
    status: CheckInStatus
    attempt: int = Field(ge=0, le=10)
    call_sid: str | None = None
    detail: dict | None = None
    occurred_at: AwareDatetime


class InternalCheckIn(CheckIn):
    journey_id: uuid.UUID
    claimed_by: str | None
    lease_expires_at: datetime | None
    call_sid: str | None


class EscalateRequest(BaseModel):
    reason: Literal["missed_checkins", "sos"]
    detail: dict | None = None


class EventRequest(BaseModel):
    kind: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    provenance: Provenance
    summary: str = Field(min_length=1, max_length=500)
    data: dict = Field(default_factory=dict)


class OutboxItem(ORM):
    id: int
    topic: str
    payload: dict
    created_at: datetime
