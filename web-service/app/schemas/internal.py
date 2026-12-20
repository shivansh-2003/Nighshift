"""Calling-service (internal API) requests and responses."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.models import (
    CheckInStatus,
    Provenance,
)
from app.schemas.base import ORM
from app.schemas.journeys import CheckIn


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
