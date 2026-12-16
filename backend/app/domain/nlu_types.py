"""Typed journey inputs shared by the form, the web voice agent and the calling service."""

import uuid
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, model_validator


class TravelMode(StrEnum):
    cab = "cab"
    auto = "auto"
    metro = "metro"
    bus = "bus"
    walk = "walk"
    own_vehicle = "own_vehicle"
    friend = "friend"
    mixed = "mixed"
    other = "other"


class JourneyDraft(BaseModel):
    """Every field optional: a draft fills in over several form edits or voice turns."""

    origin_label: str | None = Field(None, min_length=1, max_length=200)
    destination_label: str | None = Field(None, min_length=1, max_length=200)
    start_at: AwareDatetime | None = None  # None = "now"
    expected_duration_min: int | None = Field(None, ge=5, le=720)
    expected_arrival_at: AwareDatetime | None = None
    checkin_interval_min: int | None = Field(None, ge=5, le=120)
    checkin_count: int | None = Field(None, ge=1, le=12)
    retry_attempts: int | None = Field(None, ge=0, le=5)
    escalation_contact_id: uuid.UUID | None = None
    share_location: bool | None = None
    travel_mode: TravelMode | None = None
    instructions: str | None = Field(None, max_length=1000)


# Draft fields the traveller's journey defaults can fill in when they weren't said.
DEFAULTABLE = (
    "checkin_interval_min",
    "checkin_count",
    "retry_attempts",
    "escalation_contact_id",
    "share_location",
)


# --- mid-journey changes (§5.3). Each change type has its own params model. ---


class Minutes(BaseModel):
    minutes: int = Field(ge=1, le=720)


class ArrivalAt(BaseModel):
    arrival_at: AwareDatetime


class Destination(BaseModel):
    destination_label: str = Field(min_length=1, max_length=200)


class ContactId(BaseModel):
    contact_id: uuid.UUID


class Note(BaseModel):
    note: str = Field(min_length=1, max_length=500)


class TravelModeReport(BaseModel):
    travel_mode: TravelMode
    note: str | None = Field(None, max_length=500)


class NoParams(BaseModel):
    pass


ChangeType = Literal[
    "extend_eta",
    "set_arrival",
    "change_destination",
    "set_escalation_contact",
    "report_route_change",
    "report_travel_mode",
    "pause_checkins",
    "set_checkin_interval",
    "complete_journey",
    "cancel_journey",
]

PARAMS: dict[str, type[BaseModel]] = {
    "extend_eta": Minutes,
    "set_arrival": ArrivalAt,
    "change_destination": Destination,
    "set_escalation_contact": ContactId,
    "report_route_change": Note,
    "report_travel_mode": TravelModeReport,
    "pause_checkins": Minutes,
    "set_checkin_interval": Minutes,
    "complete_journey": NoParams,
    "cancel_journey": NoParams,
}

# Confirmation policy (§5.3): everything else needs an explicit confirm.
APPLY_IMMEDIATELY = frozenset({"extend_eta", "set_arrival", "report_route_change", "report_travel_mode"})


class JourneyChange(BaseModel):
    type: ChangeType
    params: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_params(self) -> "JourneyChange":
        # Validate against the type's params model and store JSON-safe values (stored as jsonb).
        self.params = PARAMS[self.type].model_validate(self.params).model_dump(mode="json")
        return self


class JourneyChangeSet(BaseModel):
    changes: Annotated[list[JourneyChange], Field(min_length=1, max_length=10)]
    utterance: str | None = Field(None, max_length=2000)
