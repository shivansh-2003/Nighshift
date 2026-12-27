"""Emergency contacts."""

import uuid
from datetime import datetime

from sqlalchemy import (
    ForeignKey,
    Index,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, pg_enum, uuid_pk
from app.models.enums import ConsentStatus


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
    # What the traveller offers and what the contact agreed to receive. Only what is in both is shared.
    traveller_permissions: Mapped[dict] = mapped_column(
        default=lambda: {"calls": True, "journey": True, "location": False}
    )
    contact_permissions: Mapped[dict] = mapped_column(default=dict)
    deleted_at: Mapped[datetime | None]
