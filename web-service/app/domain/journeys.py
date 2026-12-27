"""Journey lifecycle: drafts, confirm, the state machine, cancel/complete/escalate, SOS, and the
contact-removal rule. Mid-journey change sets live in changes.py and call into this module.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, Invalid, NotFound, VersionConflict
from app.domain import alerts, contacts, schedule
from app.domain.events import local_time, outbox, record, touch
from app.domain.nlu_types import DEFAULTABLE, JourneyDraft
from app.domain.users import get_defaults
from app.models import (
    Actor,
    AlertKind,
    ChangeStatus,
    CheckIn,
    CheckInStatus,
    Journey,
    JourneyChangeRow,
    JourneyDefaults,
    JourneyEvent,
    JourneyStatus,
    Provenance,
    User,
    Via,
)

S = JourneyStatus
TRANSITIONS: dict[JourneyStatus, set[JourneyStatus]] = {
    S.draft: {S.scheduled, S.active},
    S.scheduled: {S.active, S.cancelled},
    S.active: {S.completed, S.cancelled, S.escalated},
    S.escalated: {S.completed, S.cancelled},
    S.completed: set(),
    S.cancelled: set(),
}
OPEN = (S.scheduled, S.active, S.escalated)  # confirmed and not yet finished
DRAFT_TTL = timedelta(minutes=30)
LATE_START = timedelta(minutes=2)
ACTOR_FOR: dict[Via, Actor] = {
    Via.form: Actor.traveller_web,
    Via.voice_web: Actor.traveller_voice_web,
    Via.voice_call: Actor.traveller_voice_call,
}
CONTACT_DEFAULT_FIELD = {"escalation_contact_id": "default_contact_id"}


def now() -> datetime:
    return datetime.now(UTC)


# --- loading ---


async def get_journey(
    db: AsyncSession, user_id: uuid.UUID, journey_id: uuid.UUID, *, lock: bool = False
) -> Journey:
    """Scoped by owner: another user's journey is indistinguishable from a missing one (404)."""
    query = select(Journey).where(Journey.id == journey_id, Journey.user_id == user_id)
    journey = await db.scalar(query.with_for_update() if lock else query)
    if not journey:
        raise NotFound("Journey not found.")
    return journey


async def get_checkins(db: AsyncSession, journey_id: uuid.UUID) -> Sequence[CheckIn]:
    return (
        await db.scalars(select(CheckIn).where(CheckIn.journey_id == journey_id).order_by(CheckIn.seq))
    ).all()


async def get_events(db: AsyncSession, journey_id: uuid.UUID) -> Sequence[JourneyEvent]:
    query = select(JourneyEvent).where(JourneyEvent.journey_id == journey_id)
    return (await db.scalars(query.order_by(JourneyEvent.occurred_at, JourneyEvent.created_at))).all()


async def get_open_proposal(db: AsyncSession, journey_id: uuid.UUID) -> JourneyChangeRow | None:
    return await db.scalar(
        select(JourneyChangeRow).where(
            JourneyChangeRow.journey_id == journey_id, JourneyChangeRow.status == ChangeStatus.proposed
        )
    )


def next_checkin_at(checkins: Sequence[CheckIn]) -> datetime | None:
    return min((c.due_at for c in checkins if c.status == CheckInStatus.pending), default=None)


def check_version(journey: Journey, base_version: int | None) -> None:
    if base_version is not None and base_version != journey.version:
        raise VersionConflict(journey)


def _transition(journey: Journey, to: JourneyStatus) -> None:
    if to not in TRANSITIONS[journey.status]:
        raise Conflict(f"A {journey.status.value} journey can't become {to.value}.")
    journey.status = to


# --- drafts ---


def missing_fields(journey: Journey | JourneyDraft, defaults: JourneyDefaults) -> list[str]:
    """Required fields still empty after defaults are applied. Voice asks for these; the form highlights them."""
    missing = [f for f in ("origin_label", "destination_label") if not getattr(journey, f)]
    if journey.expected_duration_min is None and journey.expected_arrival_at is None:
        missing.append("expected_duration_min")
    missing += [
        f
        for f in DEFAULTABLE
        if getattr(journey, f) is None and getattr(defaults, CONTACT_DEFAULT_FIELD.get(f, f)) is None
    ]
    return missing


def defaults_applied(journey: Journey, defaults: JourneyDefaults) -> dict:
    """Fields the traveller didn't give that confirm will take from their defaults (read back on voice)."""
    return {
        f: value
        for f in DEFAULTABLE
        if getattr(journey, f) is None
        and (value := getattr(defaults, CONTACT_DEFAULT_FIELD.get(f, f))) is not None
    }


def preview_checkins(journey: Journey, defaults: JourneyDefaults) -> list[datetime]:
    """The check-in times confirming now would schedule (shown on the review screen)."""
    t = now()
    start = max(journey.start_at or t, t)  # as confirm_journey sets it
    arrival = journey.expected_arrival_at or (
        start + timedelta(minutes=journey.expected_duration_min) if journey.expected_duration_min else None
    )
    interval = journey.checkin_interval_min or defaults.checkin_interval_min
    count = journey.checkin_count or defaults.checkin_count
    return schedule.cadence(start, interval, count, arrival) if arrival and arrival > start else []


async def draft_view(db: AsyncSession, user: User, journey: Journey) -> dict:
    """What the form and the voice card show for a draft, alongside the journey itself."""
    defaults = await get_defaults(db, user.id)
    return {
        "missing_fields": missing_fields(journey, defaults),
        "defaults_applied": defaults_applied(journey, defaults),
        "checkin_preview": preview_checkins(journey, defaults),
    }


async def check_contact(db: AsyncSession, user: User, contact_id: uuid.UUID | None) -> None:
    if contact_id is None:
        return
    contact = await contacts.get_contact(db, user.id, contact_id)
    if not contacts.is_escalation_eligible(contact):
        raise Invalid(contacts.why_not_eligible(contact), field="escalation_contact_id")


async def create_draft(db: AsyncSession, user: User, draft: JourneyDraft, via: Via) -> Journey:
    await check_contact(db, user, draft.escalation_contact_id)
    journey = Journey(user_id=user.id, status=S.draft, version=1, created_via=via, **draft.model_dump())
    db.add(journey)
    await db.flush()
    record(
        db,
        journey,
        "journey_created",
        "Journey draft started.",
        provenance=Provenance.user_confirmed if via == Via.form else Provenance.user_reported,
        actor=ACTOR_FOR[via],
    )
    return journey


async def update_draft(
    db: AsyncSession, user: User, journey_id: uuid.UUID, patch: JourneyDraft, base_version: int | None
) -> Journey:
    """Only fields explicitly present in `patch` change (an explicit null clears a field)."""
    journey = await get_journey(db, user.id, journey_id, lock=True)
    if journey.status != S.draft:
        raise Conflict("Only a draft can be edited this way. Use a change for a confirmed journey.")
    check_version(journey, base_version)
    values = patch.model_dump(exclude_unset=True)
    await check_contact(db, user, values.get("escalation_contact_id"))
    for field, value in values.items():
        setattr(journey, field, value)
    journey.version += 1  # drafts don't notify the calling service or log every keystroke
    await db.flush()
    return journey


async def discard_draft(db: AsyncSession, user: User, journey_id: uuid.UUID) -> None:
    journey = await get_journey(db, user.id, journey_id, lock=True)
    if journey.status != S.draft:
        raise Conflict("Only drafts can be discarded. Cancel a confirmed journey instead.")
    await db.delete(journey)


async def confirm_journey(
    db: AsyncSession,
    user: User,
    journey_id: uuid.UUID,
    base_version: int | None,
    actor: Actor = Actor.traveller_web,
) -> Journey:
    journey = await get_journey(db, user.id, journey_id, lock=True)
    if journey.status != S.draft:
        raise Conflict("This journey is already confirmed.")
    check_version(journey, base_version)

    defaults = await get_defaults(db, user.id)
    for field, value in defaults_applied(journey, defaults).items():
        setattr(journey, field, value)
    journey.retry_gap_min = defaults.retry_gap_min
    if missing := missing_fields(journey, defaults):
        detail = (
            "Add an emergency contact before starting a journey."
            if missing == ["escalation_contact_id"]
            else ("Some details are still missing.")
        )
        raise Invalid(detail, missing_fields=missing)
    await check_contact(db, user, journey.escalation_contact_id)

    t = now()
    journey.start_at = max(journey.start_at or t, t)
    if journey.expected_arrival_at is None:
        if not journey.expected_duration_min:
            raise Invalid("Give an arrival time or a duration.", field="expected_duration_min")
        journey.expected_arrival_at = journey.start_at + timedelta(minutes=journey.expected_duration_min)
    if journey.expected_arrival_at <= journey.start_at:
        raise Invalid("The arrival time must be after the start time.", field="expected_arrival_at")

    starts_now = journey.start_at <= t
    if starts_now:
        await _ensure_no_active(db, user.id)
        journey.started_at = t
    _transition(journey, S.active if starts_now else S.scheduled)
    db.add_all(schedule.plan_initial(journey))
    touch(db, journey)
    record(
        db,
        journey,
        "journey_confirmed",
        f"Journey from {journey.origin_label} to {journey.destination_label} confirmed, "
        f"arriving by {local_time(journey.expected_arrival_at, user.timezone)}.",
        provenance=Provenance.user_confirmed,
        actor=actor,
    )
    if starts_now:
        record(
            db,
            journey,
            "journey_started",
            "Monitoring started.",
            provenance=Provenance.system_generated,
            actor=Actor.system,
        )
    await _flush_one_active(db)
    return journey


async def _ensure_no_active(db: AsyncSession, user_id: uuid.UUID) -> None:
    if await db.scalar(select(Journey.id).where(Journey.user_id == user_id, Journey.status == S.active)):
        raise Conflict("You already have an active journey. Finish or cancel it before starting another.")


async def _flush_one_active(db: AsyncSession) -> None:
    """The partial unique index is the backstop for two confirms racing each other."""
    try:
        await db.flush()
    except IntegrityError as e:
        raise Conflict(
            "You already have an active journey. Finish or cancel it before starting another."
        ) from e


# --- ending and escalating ---


async def end_journey(
    db: AsyncSession, user: User, journey: Journey, to: JourneyStatus, actor: Actor, reason: str | None = None
) -> Journey:
    """Complete or cancel an already-locked journey."""
    _transition(journey, to)
    schedule.skip_remaining(await get_checkins(db, journey.id))
    if to == S.completed:
        journey.completed_at = now()
        touch(db, journey)
        record(
            db,
            journey,
            "journey_completed",
            "Traveller reported arriving safely.",
            provenance=Provenance.user_confirmed,
            actor=actor,
        )
    else:
        journey.cancelled_at = now()
        touch(db, journey, topic="journey.cancelled")
        record(
            db,
            journey,
            "journey_cancelled",
            "Journey cancelled" + (f": {reason}." if reason else "."),
            provenance=Provenance.user_confirmed,
            actor=actor,
            data={"reason": reason} if reason else None,
        )
    await alerts.close(db, journey)
    await db.flush()
    return journey


async def complete_journey(
    db: AsyncSession, user: User, journey_id: uuid.UUID, actor: Actor, base_version: int | None = None
) -> Journey:
    journey = await get_journey(db, user.id, journey_id, lock=True)
    check_version(journey, base_version)
    return await end_journey(db, user, journey, S.completed, actor)


async def cancel_journey(
    db: AsyncSession,
    user: User,
    journey_id: uuid.UUID,
    reason: str | None,
    actor: Actor = Actor.traveller_web,
    base_version: int | None = None,
) -> Journey:
    journey = await get_journey(db, user.id, journey_id, lock=True)
    check_version(journey, base_version)
    return await end_journey(db, user, journey, S.cancelled, actor, reason)


async def escalate(db: AsyncSession, journey: Journey, reason: str, detail: dict | None) -> Journey:
    """Safety rule 6: only the calling service escalates, through the internal API.
    A repeat with the same reason (a retried request) returns the journey unchanged."""
    if journey.status == S.escalated:
        last = await db.scalar(
            select(JourneyEvent)
            .where(JourneyEvent.journey_id == journey.id, JourneyEvent.kind == "escalated")
            .order_by(JourneyEvent.created_at.desc())
            .limit(1)
        )
        if last and last.data.get("reason") == reason:
            return journey
    _transition(journey, S.escalated)
    journey.escalated_at = now()
    touch(db, journey)
    record(
        db,
        journey,
        "escalated",
        "Escalated after missed check-ins." if reason == "missed_checkins" else "Escalated after an SOS.",
        provenance=Provenance.system_generated,
        actor=Actor.calling_service,
        data={"reason": reason, **(detail or {})},
    )
    kind = AlertKind.missed_checkins if reason == "missed_checkins" else AlertKind.help
    await alerts.open_alert(db, journey, kind)
    await db.flush()
    return journey


SOS_REPEAT_WINDOW = timedelta(seconds=60)
SOS_REFUSED = "An SOS can only be recorded for a journey that is scheduled, active or escalated. If you are in immediate danger, call 112."


async def request_sos(db: AsyncSession, journey: Journey, actor: Actor, note: str | None = None) -> str:
    """Records the request and queues a text to the contact, which needs neither Redis nor the voice service.
    Returns what to tell the traveller: safety rule 7, never that someone was reached or help is coming.
    A repeat within 60 s is logged but folded into the first: no second sos.requested."""
    await db.refresh(journey, with_for_update=True)  # two presses at once are one alert
    if journey.status not in OPEN:
        raise Conflict(SOS_REFUSED)
    recent = await db.scalar(
        select(JourneyEvent.id)
        .where(
            JourneyEvent.journey_id == journey.id,
            JourneyEvent.kind == "help_requested",
            JourneyEvent.data["sos"].as_boolean(),
            JourneyEvent.created_at > now() - SOS_REPEAT_WINDOW,
        )
        .limit(1)
    )
    record(
        db,
        journey,
        "help_requested",
        ("Traveller asked for help again" if recent else "Traveller asked for help")
        + (f": {note}" if note else "."),
        provenance=Provenance.user_reported,
        actor=actor,
        data={"sos": True, "folded": bool(recent), **({"note": note} if note else {})},
    )
    if not recent:
        outbox(db, "sos.requested", journey)
    contact = await alerts.open_alert(db, journey, AlertKind.help)
    await db.flush()
    told = (
        f"We're alerting {contact.name}." if contact else "Your SOS is recorded, but nobody can be alerted."
    )
    return f"{told} If you are in immediate danger, call 112."


# --- contact removal (touches journeys, so it lives here) ---


async def remove_contact(
    db: AsyncSession, user: User, contact_id: uuid.UUID, reassign_to: uuid.UUID | None
) -> None:
    contact = await contacts.get_contact(db, user.id, contact_id, lock=True)
    using = (
        await db.scalars(
            select(Journey)
            .where(
                Journey.user_id == user.id,
                Journey.escalation_contact_id == contact_id,
                Journey.status.in_(OPEN),
            )
            .with_for_update()
        )
    ).all()
    if using:
        if not reassign_to:
            raise Conflict(
                f"{contact.name} is the emergency contact for a journey that hasn't finished. Choose who replaces them.",
                journey_ids=[str(j.id) for j in using],
            )
        if reassign_to == contact_id:
            raise Invalid("Choose a different contact.")
        await check_contact(db, user, reassign_to)
        replacement = await contacts.get_contact(db, user.id, reassign_to)
        for journey in using:
            journey.escalation_contact_id = reassign_to
            touch(db, journey)
            record(
                db,
                journey,
                "escalation_contact_changed",
                f"Emergency contact changed from {contact.name} to {replacement.name} (contact removed).",
                provenance=Provenance.user_confirmed,
                actor=Actor.traveller_web,
                data={"before": str(contact_id), "after": str(reassign_to)},
            )
    await db.execute(
        update(JourneyDefaults)
        .where(JourneyDefaults.user_id == user.id, JourneyDefaults.default_contact_id == contact_id)
        .values(default_contact_id=None)
    )
    contacts.soft_delete(contact)
    await db.flush()


# --- periodic work (worker.py) ---


async def start_due_journeys(db: AsyncSession) -> int:
    """scheduled → active once start_at passes. A traveller with a journey already active keeps the
    scheduled one waiting until the active one ends (one active journey per user)."""
    due = (
        await db.scalars(
            select(Journey)
            .where(Journey.status == S.scheduled, Journey.start_at <= now())
            .order_by(Journey.start_at)
            .with_for_update(skip_locked=True)
        )
    ).all()
    started = 0
    for journey in due:
        if await db.scalar(
            select(Journey.id).where(Journey.user_id == journey.user_id, Journey.status == S.active)
        ):
            continue
        _transition(journey, S.active)
        journey.started_at = now()
        if not journey.start_at:
            continue  # a confirmed journey always has one; skip rather than guess
        if journey.started_at - journey.start_at > LATE_START:
            # Started late (it waited behind another journey): restart the cadence from now
            # rather than firing every overdue check-in at once.
            checkins = await get_checkins(db, journey.id)
            for c in checkins:
                if c.status == CheckInStatus.pending:
                    c.status = CheckInStatus.superseded
            db.add_all(schedule.recompute(journey, checkins, journey.started_at))
        touch(db, journey)
        record(
            db,
            journey,
            "journey_started",
            "Monitoring started.",
            provenance=Provenance.system_generated,
            actor=Actor.system,
        )
        await db.flush()
        started += 1
    return started


async def expire_drafts(db: AsyncSession) -> None:
    await db.execute(delete(Journey).where(Journey.status == S.draft, Journey.updated_at < now() - DRAFT_TTL))
