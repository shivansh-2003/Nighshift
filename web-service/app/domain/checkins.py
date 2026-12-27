"""Check-in pickup and outcomes for the calling service (§7)."""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, and_, case, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.core.config import settings
from app.core.errors import Conflict, Invalid, NotFound
from app.domain import alerts, contacts, location
from app.domain.contacts import get_contact
from app.domain.events import event_payload, local_time, record
from app.domain.journeys import get_checkins, get_events, now
from app.models import Actor, CheckIn, CheckInStatus, Journey, JourneyStatus, OutboxEvent, Provenance, User

C = CheckInStatus
OUTCOMES = frozenset({C.confirmed_safe, C.help_requested, C.no_answer, C.unreachable, C.failed, C.uncertain})
MISSED = frozenset({C.no_answer, C.unreachable, C.failed, C.uncertain})  # outcomes that earn a retry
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


def retryReady(before: datetime) -> ColumnElement[bool]:
    """A missed check-in whose retries aren't used up and whose gap has passed (on an active journey)."""
    gap = func.make_interval(0, 0, 0, 0, 0, Journey.retry_gap_min)
    return and_(
        CheckIn.status.in_(MISSED),
        CheckIn.attempt < Journey.retry_attempts,
        CheckIn.outcome_at + gap <= before,
    )


def dueOrRetry(before: datetime) -> ColumnElement[bool]:
    return and_(
        Journey.status == JourneyStatus.active,
        or_(and_(CheckIn.status == C.pending, CheckIn.due_at <= before), retryReady(before)),
    )


async def list_due(db: AsyncSession, before: datetime, limit: int) -> Sequence[CheckIn]:
    """Pending check-ins that are due, plus missed ones whose retry is due. The Redis stream is the fast
    path; this is the safety net that survives a voice-service crash mid-retry."""
    return (
        await db.scalars(
            select(CheckIn)
            .join(Journey, Journey.id == CheckIn.journey_id)
            .where(dueOrRetry(before))
            .order_by(CheckIn.due_at)
            .limit(limit)
        )
    ).all()


async def emit_due(db: AsyncSession, limit: int = 200) -> None:
    """One checkin.due per (check-in, attempt) that is due and hasn't been announced yet. A retry's
    attempt is the next one to dial. ponytail: Python loop, fine for a few hundred a tick; make it one
    INSERT .. SELECT if ticks ever lag."""
    t = now()
    attempt = case((CheckIn.status == C.pending, CheckIn.attempt), else_=CheckIn.attempt + 1)
    announced = exists().where(
        OutboxEvent.topic == "checkin.due",
        OutboxEvent.check_in_id == CheckIn.id,
        OutboxEvent.attempt == attempt,
    )
    rows = (
        await db.execute(
            select(CheckIn, Journey, attempt)
            .join(Journey, Journey.id == CheckIn.journey_id)
            .where(dueOrRetry(t), ~announced)
            .order_by(CheckIn.due_at)
            .limit(limit)
        )
    ).all()
    for checkin, journey, nextAttempt in rows:
        # The unique index is the real guard; a lost race is a no-op, not an error.
        await db.execute(
            insert(OutboxEvent)
            .values(
                topic="checkin.due",
                check_in_id=checkin.id,
                attempt=nextAttempt,
                payload=event_payload("checkin.due", journey, checkin.id, nextAttempt),
            )
            .on_conflict_do_nothing()
        )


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


async def journeyOf(db: AsyncSession, checkin: CheckIn) -> Journey:
    journey = await db.get(Journey, checkin.journey_id)
    if not journey:
        raise NotFound("Journey not found.")
    return journey


async def claim(db: AsyncSession, checkin_id: uuid.UUID, worker_id: str, lease_sec: int) -> CheckIn:
    checkin = await _get(db, checkin_id, skip_locked=True)
    journey = await journeyOf(db, checkin)
    t = now()
    retry = checkin.status in MISSED
    if checkin.status != C.pending and not retry:
        raise Conflict(f"This check-in is {checkin.status.value}.", checkin_status=checkin.status.value)
    if journey.status != JourneyStatus.active:
        raise Conflict(
            f"The journey is {journey.status.value}; don't call.", journey_status=journey.status.value
        )
    if not retry and checkin.due_at > t:
        raise Conflict("This check-in isn't due yet.", due_at=checkin.due_at.isoformat())
    if retry:
        gap = timedelta(minutes=journey.retry_gap_min or 0)
        if (
            checkin.attempt >= (journey.retry_attempts or 0)
            or not checkin.outcome_at
            or checkin.outcome_at + gap > t
        ):
            raise Conflict("No retry is due for this check-in.", checkin_status=checkin.status.value)
        # The retry is the next attempt. Clearing outcome_at lets that attempt post its own outcome; the
        # earlier attempt stays in the journey's events.
        checkin.attempt, checkin.outcome_at = checkin.attempt + 1, None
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
    if checkin.status == C.superseded:
        raise Conflict("This check-in was superseded; the outcome wasn't recorded.")
    if checkin.status == C.pending:
        raise Conflict("Claim the check-in before posting an outcome.")
    # A skipped row means the journey ended while the call was claimed: the call still happened, so the
    # outcome is stored (spec §7). It never changes the journey's status.
    if not checkin.outcome_at and attempt < checkin.attempt:
        raise Conflict("A newer attempt is already underway for this check-in.")
    if checkin.outcome_at and attempt <= checkin.attempt:
        raise Conflict("A different outcome is already recorded for this attempt.")
    checkin.status, checkin.attempt, checkin.outcome_at = status, attempt, occurred_at
    checkin.call_sid, checkin.outcome_detail, checkin.lease_expires_at = (
        call_sid or checkin.call_sid,
        detail,
        None,
    )

    journey = await journeyOf(db, checkin)
    user = await db.get(User, journey.user_id)
    if not user:
        raise NotFound("Traveller not found.")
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
    result = await db.execute(
        update(CheckIn)
        .where(CheckIn.status == C.claimed, CheckIn.lease_expires_at < now())
        .values(status=C.pending, claimed_by=None, claimed_at=None, lease_expires_at=None)
    )
    metrics.inc("leases_expired", getattr(result, "rowcount", 0) or 0)


async def call_context(db: AsyncSession, journey: Journey) -> dict:
    """Everything the in-call agent needs, in one read."""
    user = await db.get(User, journey.user_id)
    if not user:
        raise NotFound("Traveller not found.")
    if journey.status == JourneyStatus.draft or not journey.escalation_contact_id:
        raise Conflict("This journey has no escalation contact yet, so there is nothing to call.")
    contact = await get_contact(db, user.id, journey.escalation_contact_id, include_deleted=True)
    checkins = await get_checkins(db, journey.id)
    confirmed = [c for c in checkins if c.status == C.confirmed_safe and c.outcome_at]
    allowed = contacts.permissions(contact)
    alert = await alerts.current(db, journey)
    events = (await get_events(db, journey.id))[-10:]
    if not allowed["journey"]:  # other summaries name the route; the voice service needs these for "when"
        events = [e for e in events if e.kind == "help_requested"]
    # Nobody but the traveller sees a location without an alert, so there is none to send, or look up, before.
    shared = allowed["location"] and bool(journey.share_location)
    place = await location.named(journey) if shared and alert else None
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
        "origin_label": journey.origin_label if allowed["journey"] else None,
        "destination_label": journey.destination_label if allowed["journey"] else None,
        "expected_arrival_at": journey.expected_arrival_at if allowed["journey"] else None,
        "last_confirmed_checkin_at": max((c.outcome_at for c in confirmed if c.outcome_at), default=None),
        "escalation_contact": {
            "id": contact.id,
            "name": contact.name,
            "phone_e164": contact.phone_e164,
            "relationship": contact.relationship,
            # The voice service takes null as "may be alerted", which is only true while consent isn't required.
            "consent_status": contact.consent_status
            or ("not_invited" if settings.consent_required else None),
            "permissions": {"calls": allowed["calls"]},
        },
        "escalation_preference": user.escalation_preference,
        "alert": {"sms_status": alert[1].status, "sms_sent_at": alert[1].sent_at} if alert else None,
        "share_location": shared,
        "last_location": {"label": place.get("label"), "recorded_at": place["recorded_at"]}
        if place
        else None,
        "retry_policy": {"retry_attempts": journey.retry_attempts, "retry_gap_min": journey.retry_gap_min},
        "travel_mode": journey.travel_mode,
        "checkins": [{"id": c.id, "seq": c.seq, "due_at": c.due_at, "status": c.status} for c in checkins],
        "recent_events": [
            {"occurred_at": e.occurred_at, "kind": e.kind, "summary": e.summary, "provenance": e.provenance}
            for e in events
        ],
    }


async def fail_stuck(db: AsyncSession) -> None:
    """A call with no outcome after CHECKIN_STUCK_MIN is a crashed call: mark it failed (so it is
    retried like any missed call) and say so in the log."""
    cutoff = now() - timedelta(minutes=settings.checkin_stuck_min)
    stuck = (
        await db.scalars(
            select(CheckIn)
            .where(CheckIn.status == C.in_progress, CheckIn.updated_at < cutoff)
            .with_for_update(skip_locked=True)
        )
    ).all()
    metrics.inc("stuck_calls_failed", len(stuck))
    for checkin in stuck:
        journey = await journeyOf(db, checkin)
        checkin.status, checkin.outcome_at = C.failed, now()
        checkin.outcome_detail = {"reason": "no outcome reported", "stuck_min": settings.checkin_stuck_min}
        record(
            db,
            journey,
            "checkin_missed",
            f"Check-in {checkin.seq} call never reported back and was marked failed.",
            provenance=Provenance.system_generated,
            actor=Actor.system,
            data={
                "checkin_id": str(checkin.id),
                "status": "failed",
                "attempt": checkin.attempt,
                "stuck": True,
            },
        )
