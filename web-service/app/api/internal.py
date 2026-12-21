"""Service-to-service API for the calling service (§7). Bearer token auth, no cookies, no CORS."""

import secrets
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import select

from app.api.idempotency import IdempotentRoute
from app.api.journeys import detail_out, proposal_out
from app.core import metrics
from app.core.config import settings
from app.core.db import DB
from app.core.errors import Conflict, NotFound, Unauthorized
from app.domain import changes, checkins, journeys
from app.domain.events import record
from app.domain.nlu_types import JourneyChangeSet
from app.models import Actor, CheckIn, Journey, OutboxEvent, User, Via
from app.schemas import (
    ChangeRequest,
    ChangeResult,
    ClaimRequest,
    EscalateRequest,
    EventRequest,
    InternalCheckIn,
    JourneyDetail,
    OutboxItem,
    OutcomeRequest,
    SosRequest,
    SosResult,
    StartedRequest,
)
from app.schemas import Journey as JourneyOut


def service_auth(authorization: Annotated[str | None, Header()] = None) -> None:
    token = (authorization or "").removeprefix("Bearer ").strip()
    # Compare against every accepted token (two at once allows rotation).
    if not token or not any(secrets.compare_digest(token, t) for t in settings.internal_tokens):
        raise Unauthorized("Invalid service token.")


router = APIRouter(
    prefix="/internal/v1",
    tags=["internal"],
    dependencies=[Depends(service_auth)],
    route_class=IdempotentRoute,
)


async def owned(db: DB, journey_id: uuid.UUID, *, lock: bool = False) -> tuple[Journey, User]:
    """Load a journey with its traveller, so internal calls reuse the user-scoped domain functions."""
    owner_id = await db.scalar(select(Journey.user_id).where(Journey.id == journey_id))
    user = owner_id and await db.get(User, owner_id)
    if not user:
        raise NotFound("Journey not found.")
    return await journeys.get_journey(db, user.id, journey_id, lock=lock), user


# --- check-ins ---


@router.get("/checkins/due", response_model=list[InternalCheckIn])
async def due(db: DB, before: datetime, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> Sequence[CheckIn]:
    return await checkins.list_due(db, before, limit)


@router.post("/checkins/{checkin_id}/claim", response_model=InternalCheckIn)
async def claim(checkin_id: uuid.UUID, body: ClaimRequest, db: DB) -> CheckIn:
    try:
        return await checkins.claim(db, checkin_id, body.worker_id, body.lease_sec)
    except Conflict:
        metrics.inc("claim_conflicts")  # expected low; a spike means duplicate consumers
        raise


@router.post("/checkins/{checkin_id}/started", response_model=InternalCheckIn)
async def started(checkin_id: uuid.UUID, body: StartedRequest, db: DB) -> CheckIn:
    return await checkins.mark_started(db, checkin_id, body.call_sid)


@router.post("/checkins/{checkin_id}/outcome", response_model=InternalCheckIn)
async def outcome(checkin_id: uuid.UUID, body: OutcomeRequest, db: DB) -> CheckIn:
    return await checkins.record_outcome(
        db, checkin_id, body.status, body.attempt, body.call_sid, body.detail, body.occurred_at
    )


# --- journeys ---


@router.get("/journeys/{journey_id}/call-context")
async def call_context(journey_id: uuid.UUID, db: DB) -> dict:
    journey, _ = await owned(db, journey_id)
    return await checkins.call_context(db, journey)


@router.post("/journeys/{journey_id}/changes", response_model=ChangeResult)
async def propose_changes(journey_id: uuid.UUID, body: ChangeRequest, db: DB) -> ChangeResult:
    _, user = await owned(db, journey_id)
    cs = JourneyChangeSet(changes=body.changes, utterance=body.utterance)
    applied, proposal, journey = await changes.propose_changes(
        db, user, journey_id, cs, Via.voice_call, body.base_version
    )
    return ChangeResult(
        applied_now=applied, proposal=proposal_out(proposal), journey=JourneyOut.model_validate(journey)
    )


@router.post("/journeys/{journey_id}/proposals/{proposal_id}/apply", response_model=JourneyDetail)
async def apply_proposal(journey_id: uuid.UUID, proposal_id: uuid.UUID, db: DB) -> JourneyDetail:
    _, user = await owned(db, journey_id)
    journey = await changes.apply_proposal(db, user, journey_id, proposal_id, Via.voice_call)
    return await detail_out(db, user, journey)


@router.post("/journeys/{journey_id}/escalate", response_model=JourneyDetail)
async def escalate(journey_id: uuid.UUID, body: EscalateRequest, db: DB) -> JourneyDetail:
    journey, user = await owned(db, journey_id, lock=True)
    await journeys.escalate(db, journey, body.reason, body.detail)
    return await detail_out(db, user, journey)


@router.post("/journeys/{journey_id}/events", status_code=201)
async def append_event(journey_id: uuid.UUID, body: EventRequest, db: DB) -> None:
    journey, _ = await owned(db, journey_id)
    record(
        db,
        journey,
        body.kind,
        body.summary,
        provenance=body.provenance,
        actor=Actor.calling_service,
        data=body.data,
    )


@router.post("/journeys/{journey_id}/sos", response_model=SosResult)
async def sos(journey_id: uuid.UUID, db: DB, body: SosRequest | None = None) -> SosResult:
    journey, _ = await owned(db, journey_id)
    await journeys.request_sos(db, journey, Actor.calling_service, body.note if body else None)
    return SosResult(recorded=True, message="SOS recorded.")


@router.get("/outbox", response_model=list[OutboxItem])
async def pull_outbox(
    db: DB, after: int = 0, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> Sequence[OutboxEvent]:
    query = select(OutboxEvent).where(OutboxEvent.id > after).order_by(OutboxEvent.id).limit(limit)
    return (await db.scalars(query)).all()
