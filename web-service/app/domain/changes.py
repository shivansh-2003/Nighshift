"""Mid-journey change sets (§5.3): the confirmation policy, proposals, apply/reject and undo.

Called by the web form, the web voice agent and the calling service's in-call agent alike.
"""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, Invalid, NotFound
from app.domain import contacts, schedule
from app.domain.events import local_time, outbox, record, touch
from app.domain.journeys import (
    ACTOR_FOR,
    OPEN,
    check_contact,
    check_version,
    end_journey,
    get_checkins,
    get_journey,
    now,
)
from app.domain.nlu_types import APPLY_IMMEDIATELY, JourneyChange, JourneyChangeSet
from app.models import ChangeStatus, Journey, JourneyChangeRow, JourneyStatus, Provenance, User, Via

PROPOSAL_TTL = timedelta(minutes=5)
SCHEDULE_CHANGES = frozenset({"extend_eta", "set_arrival", "pause_checkins", "set_checkin_interval"})
REPORTS = frozenset({"report_route_change", "report_travel_mode"})
# Journey fields a change can touch; captured before applying so undo can restore them.
SNAPSHOT = (
    "destination_label",
    "expected_arrival_at",
    "escalation_contact_id",
    "checkin_interval_min",
    "travel_mode",
)


def split(cs: JourneyChangeSet) -> tuple[list[JourneyChange], list[JourneyChange]]:
    """(apply now, needs confirmation)."""
    return (
        [c for c in cs.changes if c.type in APPLY_IMMEDIATELY],
        [c for c in cs.changes if c.type not in APPLY_IMMEDIATELY],
    )


async def _lock_open(db: AsyncSession, user: User, journey_id: uuid.UUID) -> Journey:
    journey = await get_journey(db, user.id, journey_id, lock=True)
    if journey.status not in OPEN:
        raise Conflict(f"This journey is {journey.status.value}; it can't be changed.")
    return journey


async def propose_changes(
    db: AsyncSession,
    user: User,
    journey_id: uuid.UUID,
    cs: JourneyChangeSet,
    source: Via,
    base_version: int | None,
) -> tuple[list[JourneyChange], JourneyChangeRow | None, Journey]:
    """Apply the no-confirm parts now; hold the rest as one proposal. Returns (applied, proposal, journey)."""
    journey = await _lock_open(db, user, journey_id)
    check_version(journey, base_version)
    immediate, held = split(cs)
    for c in held:  # fail now rather than on confirm
        if c.type == "set_escalation_contact":
            await check_contact(db, user, uuid.UUID(c.params["contact_id"]))

    if immediate:
        row = _row(
            journey, immediate, source, cs.utterance, ChangeStatus.applied, requires_confirmation=False
        )
        db.add(row)
        await _apply(db, user, journey, row, immediate, source)

    proposal = None
    if held:
        await db.execute(  # a new proposal replaces any open one
            update(JourneyChangeRow)
            .where(
                JourneyChangeRow.journey_id == journey.id, JourneyChangeRow.status == ChangeStatus.proposed
            )
            .values(status=ChangeStatus.expired, resolved_at=now())
        )
        proposal = _row(
            journey, held, source, cs.utterance, ChangeStatus.proposed, requires_confirmation=True
        )
        db.add(proposal)
    await db.flush()
    return immediate, proposal, journey


async def apply_proposal(
    db: AsyncSession,
    user: User,
    journey_id: uuid.UUID,
    proposal_id: uuid.UUID,
    source: Via,
    base_version: int | None = None,
) -> Journey:
    journey = await _lock_open(db, user, journey_id)
    check_version(journey, base_version)
    proposal = await _get_proposal(db, journey, proposal_id)
    if proposal.proposed_at + PROPOSAL_TTL < now():
        raise Conflict("That change expired. Ask again if you still want it.")  # the worker marks it expired
    check_version(journey, proposal.base_version)
    changes = [JourneyChange.model_validate(c) for c in proposal.change["changes"]]
    proposal.status = ChangeStatus.applied
    await _apply(db, user, journey, proposal, changes, source)
    await db.flush()
    return journey


async def reject_proposal(
    db: AsyncSession, user: User, journey_id: uuid.UUID, proposal_id: uuid.UUID
) -> None:
    journey = await get_journey(db, user.id, journey_id)
    proposal = await _get_proposal(db, journey, proposal_id)
    proposal.status, proposal.resolved_at = ChangeStatus.rejected, now()
    await db.flush()


async def revert_last_change(
    db: AsyncSession, user: User, journey_id: uuid.UUID, source: Via, base_version: int | None = None
) -> Journey:
    journey = await _lock_open(db, user, journey_id)
    check_version(journey, base_version)
    row = await db.scalar(
        select(JourneyChangeRow)
        .where(JourneyChangeRow.journey_id == journey.id, JourneyChangeRow.status == ChangeStatus.applied)
        .order_by(JourneyChangeRow.resolved_at.desc())
        .limit(1)
    )
    if not row or row.before is None:
        raise Conflict("There's no change to undo.")
    restored = _restore(row.before)
    await check_contact(db, user, restored["escalation_contact_id"])  # it may have been removed since
    for field, value in restored.items():
        setattr(journey, field, value)
    types = {c["type"] for c in row.change["changes"]}
    if types & SCHEDULE_CHANGES:
        checkins = await get_checkins(db, journey.id)
        db.add_all(schedule.recompute(journey, checkins, now()))
        outbox(db, "checkins.rescheduled", journey)
    row.status, row.resolved_at = ChangeStatus.reverted, now()
    touch(db, journey)
    record(
        db,
        journey,
        "change_reverted",
        "Undid the last change: " + ", ".join(t.replace("_", " ") for t in sorted(types)) + ".",
        provenance=Provenance.user_confirmed,
        actor=ACTOR_FOR[source],
        data={"change_id": str(row.id), "restored": row.before},
    )
    await db.flush()
    return journey


async def expire_proposals(db: AsyncSession) -> None:
    await db.execute(
        update(JourneyChangeRow)
        .where(
            JourneyChangeRow.status == ChangeStatus.proposed,
            JourneyChangeRow.proposed_at < now() - PROPOSAL_TTL,
        )
        .values(status=ChangeStatus.expired, resolved_at=now())
    )


# --- internals ---


def _row(
    journey: Journey,
    changes: list[JourneyChange],
    source: Via,
    utterance: str | None,
    status: ChangeStatus,
    *,
    requires_confirmation: bool,
) -> JourneyChangeRow:
    return JourneyChangeRow(
        id=uuid.uuid4(),
        journey_id=journey.id,
        status=status,
        source=source,
        change={"changes": [c.model_dump(mode="json") for c in changes], "utterance": utterance},
        requires_confirmation=requires_confirmation,
        base_version=journey.version,
        proposed_at=now(),
        utterance=utterance,
    )


async def _get_proposal(db: AsyncSession, journey: Journey, proposal_id: uuid.UUID) -> JourneyChangeRow:
    proposal = await db.get(JourneyChangeRow, proposal_id, with_for_update=True)
    if not proposal or proposal.journey_id != journey.id:
        raise NotFound("Change not found.")
    if proposal.status != ChangeStatus.proposed:
        raise Conflict(f"That change was already {proposal.status.value}.")
    return proposal


def _snapshot(journey: Journey) -> dict:
    values = {f: getattr(journey, f) for f in SNAPSHOT}
    return {
        f: str(v) if isinstance(v, uuid.UUID) else v.isoformat() if isinstance(v, datetime) else v
        for f, v in values.items()
    }


def _restore(before: dict) -> dict:
    out = dict(before)
    out["expected_arrival_at"] = datetime.fromisoformat(before["expected_arrival_at"])
    out["escalation_contact_id"] = uuid.UUID(before["escalation_contact_id"])
    return out


async def _apply(
    db: AsyncSession,
    user: User,
    journey: Journey,
    row: JourneyChangeRow,
    changes: list[JourneyChange],
    source: Via,
) -> None:
    """Apply validated changes to a locked, open journey and log one event per change."""
    actor, tz, t = ACTOR_FOR[source], user.timezone, now()
    row.before, row.resolved_at = _snapshot(journey), t
    touch(db, journey)
    row.applied_version = journey.version
    checkins = await get_checkins(db, journey.id)
    new_checkins: list = []
    if not journey.expected_arrival_at:
        raise Conflict("This journey has no arrival time to change.")

    for change in changes:
        p, kind = change.params, change.type
        event: str
        before_arrival = journey.expected_arrival_at
        match kind:
            case "extend_eta":
                journey.expected_arrival_at += timedelta(minutes=p["minutes"])
                summary = (
                    f"ETA extended by {p['minutes']} min to {local_time(journey.expected_arrival_at, tz)}."
                )
                event = "eta_extended"
            case "set_arrival":
                arrival = datetime.fromisoformat(p["arrival_at"])
                if arrival <= t:
                    raise Invalid("The new arrival time has to be in the future.")
                journey.expected_arrival_at = arrival
                summary = f"Expected arrival changed to {local_time(arrival, tz)}."
                event = "eta_changed"
            case "change_destination":
                summary = f"Destination changed from {journey.destination_label} to {p['destination_label']}."
                journey.destination_label = p["destination_label"]
                event = "destination_changed"
            case "set_escalation_contact":
                contact = await contacts.get_contact(db, user.id, uuid.UUID(p["contact_id"]))
                if not contacts.is_escalation_eligible(contact):
                    raise Invalid(f"{contact.name} can't be your escalation contact yet.")
                journey.escalation_contact_id = contact.id
                summary = f"If you don't answer, NightShift will contact {contact.name}."
                event = "escalation_contact_changed"
            case "report_route_change":
                summary = f"Traveller reported a route change: {p['note']}"
                event = "route_change_reported"
            case "report_travel_mode":
                journey.travel_mode = p["travel_mode"]
                summary = f"Traveller switched to {p['travel_mode'].replace('_', ' ')}" + (
                    f": {p['note']}" if p.get("note") else "."
                )
                event = "travel_mode_reported"
            case "pause_checkins":
                new_checkins += schedule.pause(journey, [*checkins, *new_checkins], t, p["minutes"])
                summary = f"Check-ins paused for {p['minutes']} min."
                event = "checkins_paused"
            case "set_checkin_interval":
                journey.checkin_interval_min = p["minutes"]
                summary = f"Check-ins now every {p['minutes']} min."
                event = "checkin_interval_changed"
            case "complete_journey" | "cancel_journey":
                await end_journey(
                    db,
                    user,
                    journey,
                    JourneyStatus.completed if kind == "complete_journey" else JourneyStatus.cancelled,
                    actor,
                    reason=row.utterance,
                )
                continue  # end_journey logs its own event
        if event in ("eta_extended", "eta_changed", "checkin_interval_changed"):
            new_checkins += schedule.recompute(journey, [*checkins, *new_checkins], t)
        record(
            db,
            journey,
            event,
            summary,
            provenance=Provenance.user_reported if change.type in REPORTS else Provenance.user_confirmed,
            actor=actor,
            data={"params": p, "before_arrival": before_arrival.isoformat()}
            if change.type in SCHEDULE_CHANGES
            else {"params": p},
        )

    db.add_all(new_checkins)
    if {c.type for c in changes} & SCHEDULE_CHANGES:
        outbox(db, "checkins.rescheduled", journey)
