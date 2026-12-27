"""Invitations to contacts, one-time codes, alerts and the queue of texts. No message bodies are stored."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, pg_enum, uuid_pk
from app.models.enums import InvitationStatus, SmsStatus


class ContactInvitation(Timestamps, Base):
    __tablename__ = "contact_invitations"
    __table_args__ = (Index("ix_invitations_phone_created", "phone_e164", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    contact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("emergency_contacts.id", ondelete="CASCADE"), index=True
    )
    # Copied from the contact, so the limits on asking survive removing and re-adding them.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    phone_e164: Mapped[str] = mapped_column(Text)
    status: Mapped[InvitationStatus] = mapped_column(pg_enum(InvitationStatus), default=InvitationStatus.open)
    terms_version: Mapped[int]
    expires_at: Mapped[datetime]
    reminded_at: Mapped[datetime | None]
    responded_at: Mapped[datetime | None]


class SmsCode(Timestamps, Base):
    __tablename__ = "sms_codes"
    __table_args__ = (Index("ix_sms_codes_subject", "subject_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()  # the code itself is derived from this: core/links.py
    purpose: Mapped[str] = mapped_column(Text)  # CodePurpose
    subject_id: Mapped[uuid.UUID]  # the user or the invitation
    phone_e164: Mapped[str] = mapped_column(Text, index=True)
    expires_at: Mapped[datetime]
    attempts: Mapped[int] = mapped_column(default=0)
    used_at: Mapped[datetime | None]


class Alert(Timestamps, Base):
    """A contact was told something is wrong. Their page and the closing text hang on this."""

    __tablename__ = "alerts"

    id: Mapped[uuid.UUID] = uuid_pk()
    journey_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("emergency_contacts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # AlertKind
    opened_at: Mapped[datetime]
    closed_at: Mapped[datetime | None]


class SmsMessage(Timestamps, Base):
    __tablename__ = "sms_messages"
    __table_args__ = (
        Index(
            "ix_sms_unsent", "next_attempt_at", postgresql_where=text("status IN ('queued', 'sending')")
        ),  # the sender's scan
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str] = mapped_column(Text)  # SmsKind
    to_e164: Mapped[str] = mapped_column(Text)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("emergency_contacts.id", ondelete="CASCADE"), index=True
    )
    journey_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"))
    alert_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"))
    invitation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("contact_invitations.id", ondelete="CASCADE")
    )
    code_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sms_codes.id", ondelete="CASCADE"))
    dedupe_key: Mapped[str] = mapped_column(Text, unique=True)
    status: Mapped[SmsStatus] = mapped_column(pg_enum(SmsStatus), default=SmsStatus.queued)
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime]
    provider_sid: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None]
