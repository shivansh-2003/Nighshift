"""Operational readings: outbox lag, for /readyz, /metrics and the SOS alert."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.journeys import now
from app.models import OutboxEvent


async def outbox_lag(db: AsyncSession) -> dict:
    """Undelivered rows, the age in seconds of the oldest, and of the oldest SOS."""
    undelivered = OutboxEvent.delivered_at.is_(None)
    count, oldest = (
        await db.execute(select(func.count(), func.min(OutboxEvent.created_at)).where(undelivered))
    ).one()
    oldestSos = await db.scalar(
        select(func.min(OutboxEvent.created_at)).where(undelivered, OutboxEvent.topic == "sos.requested")
    )

    def age(t) -> float:
        return round((now() - t).total_seconds(), 1) if t else 0.0

    return {"undelivered": count, "oldest_sec": age(oldest), "oldest_sos_sec": age(oldestSos)}
