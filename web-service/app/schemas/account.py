"""Sign-up, sign-in, profile and journey defaults."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.models import (
    EscalationPreference,
    LocationSharing,
)
from app.schemas.base import ORM, Lang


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


class CodeIn(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Defaults(ORM):
    checkin_interval_min: int = Field(ge=5, le=120)
    checkin_count: int = Field(ge=1, le=12)
    retry_attempts: int = Field(ge=0, le=5)
    retry_gap_min: int = Field(ge=1, le=30)
    default_contact_id: uuid.UUID | None
    share_location: bool
