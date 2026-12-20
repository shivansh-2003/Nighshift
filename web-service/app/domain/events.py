"""Journey event log, version bumps and the outbox: written in the caller's transaction."""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Actor, Journey, JourneyEvent, OutboxEvent, Provenance


def touch(db: AsyncSession, journey: Journey, topic: str = "journey.updated") -> None:
    """Every change to a journey: bump its version and tell the calling service."""
    journey.version += 1
    outbox(db, topic, journey)


def record(
    db: AsyncSession,
    journey: Journey,
    kind: str,
    summary: str,
    *,
    provenance: Provenance,
    actor: Actor,
    data: dict | None = None,
) -> None:
    db.add(
        JourneyEvent(
            journey_id=journey.id,
            kind=kind,
            summary=summary,
            provenance=provenance,
            actor=actor,
            data=data or {},
            journey_version=journey.version,
        )
    )


def event_payload(
    topic: str, journey: Journey, checkInId: uuid.UUID | None = None, attempt: int | None = None
) -> dict:
    """The stream event (docs/INTERNAL_API.md): ids and the version only, never journey details, so a
    consumer always re-reads call-context. event_id is the outbox row id, added when the row is read."""
    return {
        "type": topic,
        "journey_id": str(journey.id),
        "check_in_id": str(checkInId) if checkInId else None,
        "version": journey.version,
        "occurred_at": datetime.now(UTC).isoformat(),
        "attempt": attempt,
    }


def outbox(db: AsyncSession, topic: str, journey: Journey) -> None:
    db.add(OutboxEvent(topic=topic, payload=event_payload(topic, journey)))


def local_time(dt: datetime, tz: str) -> str:
    """'10:15 PM' in the traveller's timezone, for human summaries."""
    return dt.astimezone(ZoneInfo(tz)).strftime("%-I:%M %p")
