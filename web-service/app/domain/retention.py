"""Retention: what we keep and for how long (docs/DECISIONS.md). Run hourly by the worker."""

from datetime import timedelta

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domain.journeys import now
from app.models import CheckIn, Journey, JourneyStatus, OutboxEvent

FINISHED = (JourneyStatus.completed, JourneyStatus.cancelled, JourneyStatus.escalated)


async def purge(db: AsyncSession) -> None:
    t = now()
    # Delivered stream events are only needed for replay; a week is plenty.
    await db.execute(
        delete(OutboxEvent).where(
            OutboxEvent.delivered_at < t - timedelta(days=settings.outbox_retention_days)
        )
    )
    # Call detail (transcript snippets) is the most personal thing stored: drop it first.
    await db.execute(
        update(CheckIn)
        .where(
            CheckIn.outcome_detail.is_not(None),
            CheckIn.outcome_at < t - timedelta(days=settings.outcome_detail_days),
        )
        .values(outcome_detail=None)
    )
    if settings.journey_retention_days:  # 0 keeps finished journeys (and their event logs) forever
        await db.execute(
            delete(Journey).where(
                Journey.status.in_(FINISHED),
                Journey.updated_at < t - timedelta(days=settings.journey_retention_days),
            )
        )
