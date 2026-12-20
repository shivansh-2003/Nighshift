"""Emergency contacts."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models import (
    ConsentStatus,
)
from app.schemas.base import ORM, Lang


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
