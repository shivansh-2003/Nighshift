"""Users, their sign-in sessions, voice tokens and journey defaults."""

import uuid
from datetime import datetime

from sqlalchemy import (
    ForeignKey,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, pg_enum, uuid_pk
from app.models.enums import EscalationPreference, LocationSharing, VoicePurpose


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
        pg_enum(LocationSharing), default=LocationSharing.off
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
    previous_refresh_hash: Mapped[str | None] = mapped_column(Text, index=True)  # replay of it = reuse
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
    share_location: Mapped[bool] = mapped_column(default=False)  # sharing is a choice, never a default
