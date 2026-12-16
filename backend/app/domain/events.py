"""Journey event log, version bumps and the outbox: written in the caller's transaction."""

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Actor, Journey, JourneyEvent, OutboxEvent, Provenance


def touch(db: AsyncSession, journey: Journey, topic: str = "journey.updated") -> None:
    """Every change to a journey: bump its version and tell the calling service."""
    journey.version += 1
    outbox(
        db, topic, {"journey_id": str(journey.id), "version": journey.version, "status": journey.status.value}
    )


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


def outbox(db: AsyncSession, topic: str, payload: dict) -> None:
    db.add(OutboxEvent(topic=topic, payload=payload))


def local_time(dt: datetime, tz: str) -> str:
    """'10:15 PM' in the traveller's timezone, for human summaries."""
    return dt.astimezone(ZoneInfo(tz)).strftime("%-I:%M %p")
