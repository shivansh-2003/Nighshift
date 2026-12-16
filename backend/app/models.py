"""SQLAlchemy models. One file: the schema reads top to bottom like the spec's §4."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    ARRAY,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    func,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSONB, list[str]: ARRAY(Text)}


def pg_enum(enum: type[StrEnum]) -> SAEnum:
    return SAEnum(enum, name=enum.__name__.lower(), values_callable=lambda e: [m.value for m in e])


# --- enums (member names equal their values, so Python and Postgres agree) ---


class LocationSharing(StrEnum):
    off = "off"
    during_active_journey = "during_active_journey"


class EscalationPreference(StrEnum):
    sms_only = "sms_only"
    sms_then_call = "sms_then_call"


class ConsentStatus(StrEnum):
    pending = "pending"
    accepted = "accepted"
    declined = "declined"
    expired = "expired"
    revoked = "revoked"
    suspended = "suspended"


class JourneyStatus(StrEnum):
    draft = "draft"
    scheduled = "scheduled"
    active = "active"
    completed = "completed"
    cancelled = "cancelled"
    escalated = "escalated"


class Via(StrEnum):
    """Where a journey or a change came from (journeys.created_via, journey_changes.source)."""

    form = "form"
    voice_web = "voice_web"
    voice_call = "voice_call"


class Provenance(StrEnum):
    user_confirmed = "user_confirmed"
    system_generated = "system_generated"
    user_reported = "user_reported"
    estimated_or_unavailable = "estimated_or_unavailable"


class Actor(StrEnum):
    traveller_web = "traveller_web"
    traveller_voice_web = "traveller_voice_web"
    traveller_voice_call = "traveller_voice_call"
    system = "system"
    calling_service = "calling_service"


class ChangeStatus(StrEnum):
    proposed = "proposed"
    applied = "applied"
    rejected = "rejected"
    reverted = "reverted"
    expired = "expired"


class CheckInStatus(StrEnum):
    pending = "pending"
    claimed = "claimed"
    in_progress = "in_progress"
    confirmed_safe = "confirmed_safe"
    help_requested = "help_requested"
    no_answer = "no_answer"
    unreachable = "unreachable"
    failed = "failed"
    uncertain = "uncertain"
    skipped = "skipped"
    superseded = "superseded"


class VoicePurpose(StrEnum):
    create_journey = "create_journey"
    modify_journey = "modify_journey"


# --- tables ---


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


class User(Timestamps, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(Text, unique=True)  # stored lower-cased
    password_hash: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    phone_e164: Mapped[str | None] = mapped_column(Text)
    phone_verified_at: Mapped[datetime | None]
    timezone: Mapped[str] = mapped_column(Text, default="UTC")
    preferred_language: Mapped[str] = mapped_column(Text, default="en")
    location_sharing_default: Mapped[LocationSharing] = mapped_column(
        pg_enum(LocationSharing), default=LocationSharing.during_active_journey
    )
    notification_channels: Mapped[list[str]] = mapped_column(default=lambda: ["sms"])
    escalation_preference: Mapped[EscalationPreference] = mapped_column(
        pg_enum(EscalationPreference), default=EscalationPreference.sms_then_call
    )


class AuthSession(Timestamps, Base):
    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    refresh_token_hash: Mapped[str] = mapped_column(Text, unique=True)
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    user_agent: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(Text)


class VoiceSessionToken(Timestamps, Base):
    __tablename__ = "voice_session_tokens"

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[VoicePurpose] = mapped_column(pg_enum(VoicePurpose))
    journey_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class EmergencyContact(Timestamps, Base):
    __tablename__ = "emergency_contacts"
    __table_args__ = (
        # Unique per user among live contacts; a soft-deleted number can be re-added.
        Index(
            "uq_contact_phone_per_user",
            "user_id",
            "phone_e164",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    phone_e164: Mapped[str] = mapped_column(Text)
    relationship: Mapped[str | None] = mapped_column(Text)
    aliases: Mapped[list[str]] = mapped_column(default=list)
    preferred_language: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(default=0)
    consent_status: Mapped[ConsentStatus | None] = mapped_column(pg_enum(ConsentStatus))
    consent_updated_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]


class JourneyDefaults(Timestamps, Base):
    __tablename__ = "journey_defaults"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    checkin_interval_min: Mapped[int] = mapped_column(default=15)
    checkin_count: Mapped[int] = mapped_column(default=3)
    retry_attempts: Mapped[int] = mapped_column(default=2)
    retry_gap_min: Mapped[int] = mapped_column(default=3)
    default_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("emergency_contacts.id", ondelete="SET NULL")
    )
    share_location: Mapped[bool] = mapped_column(default=True)


# Columns a draft may leave empty but a confirmed journey must have (enforced in the DB too).
CONFIRMED_REQUIRED = (
    "origin_label",
    "destination_label",
    "start_at",
    "expected_arrival_at",
    "checkin_interval_min",
    "checkin_count",
    "retry_attempts",
    "retry_gap_min",
    "escalation_contact_id",
    "share_location",
)


class Journey(Timestamps, Base):
    __tablename__ = "journeys"
    __table_args__ = (
        CheckConstraint(
            "status = 'draft' OR (" + " AND ".join(f"{c} IS NOT NULL" for c in CONFIRMED_REQUIRED) + ")",
            name="confirmed_journey_complete",
        ),
        # Safety rule 10: one active journey per user.
        Index(
            "uq_one_active_journey",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_journeys_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[JourneyStatus] = mapped_column(pg_enum(JourneyStatus), default=JourneyStatus.draft)
    version: Mapped[int] = mapped_column(default=1)
    origin_label: Mapped[str | None] = mapped_column(Text)
    destination_label: Mapped[str | None] = mapped_column(Text)
    origin_geo: Mapped[dict | None]
    destination_geo: Mapped[dict | None]
    start_at: Mapped[datetime | None]
    expected_duration_min: Mapped[int | None]
    expected_arrival_at: Mapped[datetime | None]
    checkin_interval_min: Mapped[int | None]
    checkin_count: Mapped[int | None]
    retry_attempts: Mapped[int | None]
    retry_gap_min: Mapped[int | None]
    escalation_contact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("emergency_contacts.id"))
    share_location: Mapped[bool | None]
    travel_mode: Mapped[str | None] = mapped_column(Text)
    instructions: Mapped[str | None] = mapped_column(Text)
    created_via: Mapped[Via] = mapped_column(pg_enum(Via))
    last_location: Mapped[dict | None]
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    escalated_at: Mapped[datetime | None]


class JourneyEvent(Base):
    __tablename__ = "journey_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    journey_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"), index=True)
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    kind: Mapped[str] = mapped_column(Text)
    provenance: Mapped[Provenance] = mapped_column(pg_enum(Provenance))
    actor: Mapped[Actor] = mapped_column(pg_enum(Actor))
    summary: Mapped[str] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(default=dict)
    journey_version: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class JourneyChangeRow(Timestamps, Base):
    __tablename__ = "journey_changes"

    id: Mapped[uuid.UUID] = uuid_pk()
    journey_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"), index=True)
    status: Mapped[ChangeStatus] = mapped_column(pg_enum(ChangeStatus))
    source: Mapped[Via] = mapped_column(pg_enum(Via))
    change: Mapped[dict]
    requires_confirmation: Mapped[bool]
    base_version: Mapped[int]
    applied_version: Mapped[int | None]
    before: Mapped[dict | None]  # journey fields before applying, so the change can be reverted
    proposed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    resolved_at: Mapped[datetime | None]
    utterance: Mapped[str | None] = mapped_column(Text)


class CheckIn(Timestamps, Base):
    __tablename__ = "check_ins"
    __table_args__ = (Index("ix_checkins_status_due", "status", "due_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    journey_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int]
    due_at: Mapped[datetime]
    status: Mapped[CheckInStatus] = mapped_column(pg_enum(CheckInStatus), default=CheckInStatus.pending)
    attempt: Mapped[int] = mapped_column(default=0)
    claimed_by: Mapped[str | None] = mapped_column(Text)
    claimed_at: Mapped[datetime | None]
    lease_expires_at: Mapped[datetime | None]
    outcome_at: Mapped[datetime | None]
    call_sid: Mapped[str | None] = mapped_column(Text)
    outcome_detail: Mapped[dict | None]


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)  # pull cursor
    topic: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    delivered_at: Mapped[datetime | None]
