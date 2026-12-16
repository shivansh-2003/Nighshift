"""Check-in pickup and outcomes for the calling service (§7)."""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.contacts import get_contact
from app.domain.events import local_time, record
from app.domain.journeys import get_checkins, get_events, now
from app.errors import Conflict, Invalid, NotFound
from app.models import Actor, CheckIn, CheckInStatus, Journey, JourneyStatus, Provenance, User

C = CheckInStatus
OUTCOMES = frozenset({C.confirmed_safe, C.help_requested, C.no_answer, C.unreachable, C.failed, C.uncertain})
EVENT_FOR = {
    C.confirmed_safe: ("checkin_confirmed_safe", Provenance.user_confirmed),
    C.help_requested: ("help_requested", Provenance.user_reported),
}
SUMMARY = {
    C.confirmed_safe: "Traveller confirmed they're safe",
    C.help_requested: "Traveller asked for help during a check-in",
    C.no_answer: "Check-in call wasn't answered",
    C.unreachable: "Traveller's phone was unreachable",
    C.failed: "Check-in call failed",
    C.uncertain: "Check-in outcome was unclear",
}


async def list_due(db: AsyncSession, before: datetime, limit: int) -> Sequence[CheckIn]:
    return (
        await db.scalars(
            select(CheckIn)
            .join(Journey, Journey.id == CheckIn.journey_id)
            .where(
                Journey.status == JourneyStatus.active, CheckIn.status == C.pending, CheckIn.due_at <= before
            )
            .order_by(CheckIn.due_at)
            .limit(limit)
        )
    ).all()


async def _get(db: AsyncSession, checkin_id: uuid.UUID, *, skip_locked: bool = False) -> CheckIn:
    checkin = await db.scalar(
        select(CheckIn).where(CheckIn.id == checkin_id).with_for_update(skip_locked=skip_locked)
    )
    if not checkin:
        # With skip_locked, a row another worker holds looks missing: report it as taken.
        if skip_locked and await db.scalar(select(CheckIn.id).where(CheckIn.id == checkin_id)):
            raise Conflict("This check-in is being claimed by another worker.")
        raise NotFound("Check-in not found.")
    return checkin


async def claim(db: AsyncSession, checkin_id: uuid.UUID, worker_id: str, lease_sec: int) -> CheckIn:
    checkin = await _get(db, checkin_id, skip_locked=True)
    if checkin.status != C.pending:
        raise Conflict(f"This check-in is {checkin.status.value}.", checkin_status=checkin.status.value)
    journey = await db.get(Journey, checkin.journey_id)
    assert journey
    if journey.status != JourneyStatus.active:
        raise Conflict(
            f"The journey is {journey.status.value}; don't call.", journey_status=journey.status.value
        )
    t = now()
    checkin.status, checkin.claimed_by, checkin.claimed_at = C.claimed, worker_id, t
    checkin.lease_expires_at = t + timedelta(seconds=lease_sec)
    await db.flush()
    return checkin


async def mark_started(db: AsyncSession, checkin_id: uuid.UUID, call_sid: str) -> CheckIn:
    checkin = await _get(db, checkin_id)
    if checkin.status not in (C.claimed, C.in_progress):
        raise Conflict(f"Claim the check-in first; it is {checkin.status.value}.")
    checkin.status, checkin.call_sid, checkin.lease_expires_at = C.in_progress, call_sid, None
    await db.flush()
    return checkin


async def record_outcome(
    db: AsyncSession,
    checkin_id: uuid.UUID,
    status: CheckInStatus,
    attempt: int,
    call_sid: str | None,
    detail: dict | None,
    occurred_at: datetime,
) -> CheckIn:
    """Idempotent on (id, attempt, status). A later attempt (a retry) may overwrite an earlier outcome.
    Outcomes on a finished journey are stored but never change the journey's status."""
    if status not in OUTCOMES:
        raise Invalid(f"{status.value} isn't a call outcome.")
    checkin = await _get(db, checkin_id)
    if checkin.outcome_at and (checkin.attempt, checkin.status) == (attempt, status):
        return checkin
    if checkin.status in (C.superseded, C.skipped):
        raise Conflict(f"This check-in was {checkin.status.value}; the outcome wasn't recorded.")
    if checkin.outcome_at and attempt <= checkin.attempt:
        raise Conflict("A different outcome is already recorded for this attempt.")
    checkin.status, checkin.attempt, checkin.outcome_at = status, attempt, occurred_at
    checkin.call_sid, checkin.outcome_detail, checkin.lease_expires_at = (
        call_sid or checkin.call_sid,
        detail,
        None,
    )

    journey = await db.get(Journey, checkin.journey_id)
    assert journey
    user = await db.get(User, journey.user_id)
    assert user
    kind, provenance = EVENT_FOR.get(status, ("checkin_missed", Provenance.system_generated))
    record(
        db,
        journey,
        kind,
        f"{SUMMARY[status]} at {local_time(occurred_at, user.timezone)} (check-in {checkin.seq}, attempt {attempt + 1}).",
        provenance=provenance,
        actor=Actor.calling_service,
        data={
            "checkin_id": str(checkin.id),
            "status": status.value,
            "attempt": attempt,
            "call_sid": call_sid,
        },
    )
    await db.flush()
    return checkin


async def release_expired_leases(db: AsyncSession) -> None:
    await db.execute(
        update(CheckIn)
        .where(CheckIn.status == C.claimed, CheckIn.lease_expires_at < now())
        .values(status=C.pending, claimed_by=None, claimed_at=None, lease_expires_at=None)
    )


async def call_context(db: AsyncSession, journey: Journey) -> dict:
    """Everything the in-call agent needs, in one read."""
    user = await db.get(User, journey.user_id)
    assert user and journey.escalation_contact_id
    contact = await get_contact(db, user.id, journey.escalation_contact_id, include_deleted=True)
    checkins = await get_checkins(db, journey.id)
    confirmed = [c for c in checkins if c.status == C.confirmed_safe and c.outcome_at]
    events = (await get_events(db, journey.id))[-10:]
    return {
        "journey_id": journey.id,
        "version": journey.version,
        "status": journey.status,
        "traveller": {
            "name": user.display_name,
            "language": user.preferred_language,
            "timezone": user.timezone,
            "phone_e164": user.phone_e164,
        },
        "origin_label": journey.origin_label,
        "destination_label": journey.destination_label,
        "expected_arrival_at": journey.expected_arrival_at,
        "last_confirmed_checkin_at": max((c.outcome_at for c in confirmed if c.outcome_at), default=None),
        "escalation_contact": {
            "id": contact.id,
            "name": contact.name,
            "phone_e164": contact.phone_e164,
            "relationship": contact.relationship,
            "consent_status": contact.consent_status,
        },
        "retry_policy": {"retry_attempts": journey.retry_attempts, "retry_gap_min": journey.retry_gap_min},
        "travel_mode": journey.travel_mode,
        "checkins": [{"id": c.id, "seq": c.seq, "due_at": c.due_at, "status": c.status} for c in checkins],
        "recent_events": [
            {"occurred_at": e.occurred_at, "kind": e.kind, "summary": e.summary, "provenance": e.provenance}
            for e in events
        ],
    }
