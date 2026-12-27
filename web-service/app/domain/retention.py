"""Retention: what we keep and for how long (docs/DECISIONS.md). Run hourly by the worker."""

from datetime import timedelta

from sqlalchemy import DateTime, delete, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domain.journeys import now
from app.models import CheckIn, Journey, JourneyStatus, OutboxEvent, SmsCode

FINISHED = (JourneyStatus.completed, JourneyStatus.cancelled, JourneyStatus.escalated)


LOCATION_AFTER_END = timedelta(hours=24)
LOCATION_MAX_AGE = timedelta(hours=48)  # for an escalated journey nobody ever closes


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
    recordedAt = Journey.last_location["recorded_at"].astext.cast(DateTime(timezone=True))
    await db.execute(
        update(Journey)
        .where(
            Journey.last_location.is_not(None),
            or_(
                Journey.completed_at < t - LOCATION_AFTER_END,
                Journey.cancelled_at < t - LOCATION_AFTER_END,
                recordedAt < t - LOCATION_MAX_AGE,
            ),
        )
        .values(last_location=None)
    )
    await db.execute(delete(SmsCode).where(SmsCode.expires_at < t - timedelta(days=1)))
    if settings.journey_retention_days:  # 0 keeps finished journeys (and their event logs) forever
        await db.execute(
            delete(Journey).where(
                Journey.status.in_(FINISHED),
                Journey.updated_at < t - timedelta(days=settings.journey_retention_days),
            )
        )
