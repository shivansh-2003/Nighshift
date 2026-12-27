"""Journey routes: thin adapters over app/domain (no journey rules here)."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, token_user_id
from app.core.db import DB, SessionLocal
from app.core.errors import Invalid
from app.domain import changes, contacts, journeys, location
from app.domain.journeys import S
from app.domain.nlu_types import JourneyChangeSet, JourneyDraft
from app.models import Actor, CheckIn, CheckInStatus, Journey, JourneyChangeRow, JourneyEvent, User, Via
from app.schemas import (
    CancelRequest,
    ChangeRequest,
    ChangeResult,
    Draft,
    DraftPatch,
    JourneyDetail,
    JourneySummary,
    LocationSaved,
    Page,
    Position,
    Proposal,
    SosRequest,
    SosResult,
    Versioned,
)
from app.schemas import Contact as ContactOut
from app.schemas import Journey as JourneyOut

router = APIRouter(prefix="/journeys", tags=["journeys"])
IfMatch = Annotated[str | None, Header(alias="If-Match")]
HISTORY = (S.completed, S.cancelled, S.escalated)
PAGE_SIZE = 20


def base_version(body: Versioned | DraftPatch | None, if_match: str | None) -> int | None:
    """`base_version` in the body wins; otherwise an `If-Match: 3` (or `"3"`) header."""
    if body is not None and body.base_version is not None:
        return body.base_version
    if if_match:
        try:
            return int(if_match.strip().removeprefix("W/").strip('"'))
        except ValueError as e:
            raise Invalid("If-Match must be the journey version number.") from e
    return None


# --- shaping responses ---


def proposal_out(row: JourneyChangeRow | None) -> Proposal | None:
    if row is None:
        return None
    return Proposal(
        id=row.id,
        status=row.status,
        source=row.source,
        changes=row.change["changes"],
        base_version=row.base_version,
        proposed_at=row.proposed_at,
        utterance=row.utterance,
    )


async def draft_out(db: DB, user: User, journey: Journey) -> Draft:
    return Draft(journey=JourneyOut.model_validate(journey), **await journeys.draft_view(db, user, journey))


async def detail_out(db: DB, user: User, journey: Journey) -> JourneyDetail:
    checkins = await journeys.get_checkins(db, journey.id)
    contact = journey.escalation_contact_id and await contacts.get_contact(
        db, user.id, journey.escalation_contact_id, include_deleted=True
    )
    return JourneyDetail(
        journey=JourneyOut.model_validate(journey),
        next_checkin_at=journeys.next_checkin_at(checkins),
        escalation_contact=ContactOut.model_validate(contact) if contact else None,
        checkins=checkins,  # type: ignore[arg-type]
        events=await journeys.get_events(db, journey.id),  # type: ignore[arg-type]
        proposal=proposal_out(await journeys.get_open_proposal(db, journey.id)),
    )


async def summaries(db: DB, rows: Sequence[Journey]) -> list[JourneySummary]:
    next_due = dict(
        (
            await db.execute(
                select(CheckIn.journey_id, func.min(CheckIn.due_at))
                .where(CheckIn.journey_id.in_([j.id for j in rows]), CheckIn.status == CheckInStatus.pending)
                .group_by(CheckIn.journey_id)
            )
        ).all()
    )
    return [
        JourneySummary.model_validate(j).model_copy(update={"next_checkin_at": next_due.get(j.id)})
        for j in rows
    ]


# --- dashboard ---


@router.get("", response_model=Page)
async def list_journeys(
    user: CurrentUser,
    db: DB,
    status: Annotated[str, Query(description="Comma-separated statuses, or `history`")] = "active,scheduled",
    cursor: datetime | None = None,
) -> Page:
    try:
        wanted = HISTORY if status == "history" else tuple(S(s) for s in status.split(","))
    except ValueError as e:
        raise Invalid(f"Unknown status in {status!r}.") from e
    query = select(Journey).where(Journey.user_id == user.id, Journey.status.in_(wanted))
    if cursor:
        query = query.where(Journey.created_at < cursor)
    rows = (await db.scalars(query.order_by(Journey.created_at.desc()).limit(PAGE_SIZE + 1))).all()
    more = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    return Page(
        items=await summaries(db, rows), next_cursor=rows[-1].created_at.isoformat() if more else None
    )


@router.get("/active", response_model=JourneySummary | None)
async def active_journey(user: CurrentUser, db: DB) -> JourneySummary | None:
    """The journey being monitored now: active, or escalated and not yet closed."""
    journey = await db.scalar(
        select(Journey)
        .where(Journey.user_id == user.id, Journey.status.in_((S.active, S.escalated)))
        .order_by(Journey.status == S.escalated, Journey.started_at.desc())  # active first
        .limit(1)
    )
    return (await summaries(db, [journey]))[0] if journey else None


async def stream_signal(db: AsyncSession, user_id: uuid.UUID) -> tuple:
    """Changes whenever a journey, its event log or any of its check-ins (claimed, started, outcome) changes."""
    mine = select(Journey.id).where(Journey.user_id == user_id)
    row = await db.execute(
        select(
            select(func.max(Journey.updated_at)).where(Journey.user_id == user_id).scalar_subquery(),
            select(func.count(Journey.id)).where(Journey.user_id == user_id).scalar_subquery(),
            select(func.max(JourneyEvent.created_at))
            .where(JourneyEvent.journey_id.in_(mine))
            .scalar_subquery(),
            select(func.max(CheckIn.updated_at)).where(CheckIn.journey_id.in_(mine)).scalar_subquery(),
        )
    )
    return tuple(row.one())


@router.get("/stream", response_class=StreamingResponse)
async def stream(request: Request) -> StreamingResponse:
    """Server-Sent Events: `{"changed": true}` whenever any of the user's journeys (or their events)
    change; clients re-fetch over REST. ponytail: polls the DB each second per open stream; switch to
    LISTEN/NOTIFY if many dashboards are open at once."""
    user_id = token_user_id(request)

    async def events() -> AsyncIterator[str]:
        last, ticks = None, 0
        while not await request.is_disconnected():
            async with SessionLocal() as db:
                current = await stream_signal(db, user_id)
            if last is not None and current != last:
                yield 'data: {"changed": true}\n\n'
            elif ticks % 15 == 0:
                yield ": keep-alive\n\n"
            last, ticks = current, ticks + 1
            await asyncio.sleep(1)

    # no-transform stops proxies (including Next's rewrite) from gzipping and buffering the stream.
    headers = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


# --- drafts and confirm ---


@router.post("/drafts", response_model=Draft, status_code=201)
async def create_draft(body: JourneyDraft, user: CurrentUser, db: DB) -> Draft:
    return await draft_out(db, user, await journeys.create_draft(db, user, body, Via.form))


@router.patch("/{journey_id}/draft", response_model=Draft)
async def update_draft(
    journey_id: uuid.UUID, body: DraftPatch, user: CurrentUser, db: DB, if_match: IfMatch = None
) -> Draft:
    patch = JourneyDraft.model_validate(body.model_dump(exclude_unset=True, exclude={"base_version"}))
    journey = await journeys.update_draft(db, user, journey_id, patch, base_version(body, if_match))
    return await draft_out(db, user, journey)


@router.delete("/{journey_id}/draft", status_code=204)
async def discard_draft(journey_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    await journeys.discard_draft(db, user, journey_id)


@router.post("/{journey_id}/confirm", response_model=JourneyDetail)
async def confirm(
    journey_id: uuid.UUID, user: CurrentUser, db: DB, body: Versioned | None = None, if_match: IfMatch = None
) -> JourneyDetail:
    journey = await journeys.confirm_journey(db, user, journey_id, base_version(body, if_match))
    return await detail_out(db, user, journey)


# --- one journey ---


@router.get("/{journey_id}", response_model=JourneyDetail)
async def get_journey(journey_id: uuid.UUID, user: CurrentUser, db: DB) -> JourneyDetail:
    return await detail_out(db, user, await journeys.get_journey(db, user.id, journey_id))


@router.post("/{journey_id}/changes", response_model=ChangeResult)
async def propose_changes(
    journey_id: uuid.UUID, body: ChangeRequest, user: CurrentUser, db: DB, if_match: IfMatch = None
) -> ChangeResult:
    cs = JourneyChangeSet(changes=body.changes, utterance=body.utterance)
    applied, proposal, journey = await changes.propose_changes(
        db, user, journey_id, cs, Via.form, base_version(body, if_match)
    )
    return ChangeResult(
        applied_now=applied, proposal=proposal_out(proposal), journey=JourneyOut.model_validate(journey)
    )


@router.post("/{journey_id}/proposals/{proposal_id}/apply", response_model=JourneyDetail)
async def apply_proposal(
    journey_id: uuid.UUID,
    proposal_id: uuid.UUID,
    user: CurrentUser,
    db: DB,
    body: Versioned | None = None,
    if_match: IfMatch = None,
) -> JourneyDetail:
    journey = await changes.apply_proposal(
        db, user, journey_id, proposal_id, Via.form, base_version(body, if_match)
    )
    return await detail_out(db, user, journey)


@router.post("/{journey_id}/proposals/{proposal_id}/reject", status_code=204)
async def reject_proposal(journey_id: uuid.UUID, proposal_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    await changes.reject_proposal(db, user, journey_id, proposal_id)


@router.post("/{journey_id}/revert-last-change", response_model=JourneyDetail)
async def revert_last_change(
    journey_id: uuid.UUID, user: CurrentUser, db: DB, body: Versioned | None = None, if_match: IfMatch = None
) -> JourneyDetail:
    journey = await changes.revert_last_change(db, user, journey_id, Via.form, base_version(body, if_match))
    return await detail_out(db, user, journey)


@router.post("/{journey_id}/cancel", response_model=JourneyDetail)
async def cancel(
    journey_id: uuid.UUID,
    user: CurrentUser,
    db: DB,
    body: CancelRequest | None = None,
    if_match: IfMatch = None,
) -> JourneyDetail:
    journey = await journeys.cancel_journey(
        db, user, journey_id, body.reason if body else None, base_version=base_version(body, if_match)
    )
    return await detail_out(db, user, journey)


@router.post("/{journey_id}/complete", response_model=JourneyDetail)
async def complete(
    journey_id: uuid.UUID, user: CurrentUser, db: DB, body: Versioned | None = None, if_match: IfMatch = None
) -> JourneyDetail:
    journey = await journeys.complete_journey(
        db, user, journey_id, Actor.traveller_web, base_version(body, if_match)
    )
    return await detail_out(db, user, journey)


@router.post("/{journey_id}/sos", response_model=SosResult)
async def sos(journey_id: uuid.UUID, user: CurrentUser, db: DB, body: SosRequest | None = None) -> SosResult:
    journey = await journeys.get_journey(db, user.id, journey_id)
    message = await journeys.request_sos(db, journey, Actor.traveller_web, body.note if body else None)
    return SosResult(recorded=True, message=message)


@router.put("/{journey_id}/location", response_model=LocationSaved)
async def save_location(journey_id: uuid.UUID, body: Position, user: CurrentUser, db: DB) -> LocationSaved:
    """`saved: false` means ignored: sharing is off, the journey isn't under way, or a newer one is saved."""
    journey = await journeys.get_journey(db, user.id, journey_id, lock=True)
    return LocationSaved(saved=await location.save(db, journey, **body.model_dump()))


@router.delete("/{journey_id}/location", status_code=204)
async def stop_sharing_location(journey_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    await location.stop(db, await journeys.get_journey(db, user.id, journey_id, lock=True))
