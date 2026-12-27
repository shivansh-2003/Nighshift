"""Journeys, their event log, change proposals, check-ins and the outbox."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, pg_enum, uuid_pk
from app.models.enums import Actor, ChangeStatus, CheckInStatus, JourneyStatus, Provenance, Via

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
    # {lat, lng, accuracy_m, recorded_at} and, once an alert needed it, a place name in `label`. Latest only.
    last_location: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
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
    __table_args__ = (
        # One checkin.due per (check-in, attempt): overlapping worker ticks can't duplicate it.
        Index(
            "uq_outbox_checkin_due",
            "check_in_id",
            "attempt",
            unique=True,
            postgresql_where=text("topic = 'checkin.due'"),
        ),
        Index(
            "ix_outbox_undelivered", "id", postgresql_where=text("delivered_at IS NULL")
        ),  # the relay's scan
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)  # pull cursor
    topic: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict]  # the stream event (docs/INTERNAL_API.md), minus event_id, which is `id`
    check_in_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("check_ins.id", ondelete="CASCADE"))
    attempt: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    delivered_at: Mapped[datetime | None]
