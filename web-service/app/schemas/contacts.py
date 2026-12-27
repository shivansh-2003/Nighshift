"""Emergency contacts."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, computed_field

from app.domain.contacts import is_escalation_eligible
from app.models import ConsentStatus, SmsStatus
from app.schemas.base import ORM, Lang


class Permissions(BaseModel):
    calls: bool
    journey: bool
    location: bool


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
    traveller_permissions: Permissions | None = None


class Invitation(ORM):
    """The one still waiting for an answer."""

    expires_at: datetime
    reminded_at: datetime | None


class Contact(ORM):
    id: uuid.UUID
    name: str
    phone_e164: str
    relationship: str | None
    aliases: list[str]
    preferred_language: str | None
    priority: int
    consent_status: ConsentStatus | None
    consent_updated_at: datetime | None
    traveller_permissions: dict[str, bool]
    contact_permissions: dict[str, bool]
    invitation: Invitation | None = None
    deleted_at: datetime | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def eligible(self) -> bool:
        """Can be alerted now. Only the server knows: it depends on CONSENT_REQUIRED."""
        return is_escalation_eligible(self)  # type: ignore[arg-type]  # the fields it reads are here too


class Message(ORM):
    """A text we sent to a contact. The words aren't kept."""

    kind: str
    status: SmsStatus
    created_at: datetime
    sent_at: datetime | None
    error_code: str | None
