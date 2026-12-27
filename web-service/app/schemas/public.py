"""Pages for contacts, who have no account. The token is always in the body, so it stays out of server logs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.contacts import Permissions


class Link(BaseModel):
    token: str = Field(max_length=100)


class AcceptInvite(Link):
    code: str = Field(pattern=r"^[0-9]{6}$")
    permissions: Permissions


class DeclineInvite(Link):
    unknown_person: bool = False


class Invite(BaseModel):
    state: Literal["open", "accepted", "declined", "expired", "ended"]
    traveller_name: str
    traveller_phone_last4: str | None
    contact_name: str
    terms_version: int
    expires_at: datetime
    offered: Permissions
    agreed: Permissions | None


class SeenAt(BaseModel):
    lat: float
    lng: float
    accuracy_m: float
    label: str | None = None
    recorded_at: datetime
    age_sec: int  # always show it: this is the last known position, not where they are


class AlertPage(BaseModel):
    """Everything is null once the alert has ended. A null while it lasts wasn't shared or isn't known."""

    ended: bool
    traveller_name: str
    traveller_phone: str | None = None
    timezone: str | None = None
    kind: Literal["missed_checkins", "help"] | None = None
    opened_at: datetime | None = None
    origin: str | None = None
    destination: str | None = None
    expected_arrival_at: datetime | None = None
    last_confirmed_at: datetime | None = None
    location_shared: bool = False
    location: SeenAt | None = None
