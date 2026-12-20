"""Outbox relay: copies undelivered outbox rows to Redis Streams for the voice service.

`sos.requested` goes to voice:sos, everything else to voice:checkins. A row is marked delivered only after
XADD succeeds, so a Redis outage leaves rows in Postgres and nothing is lost. Delivery is at least once:
consumers dedupe on event_id (the outbox row id).
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select, text

from app.core.config import settings
from app.core.db import SessionLocal
from app.models import OutboxEvent

log = logging.getLogger(__name__)
LOCK_KEY = 0x4E5352  # "NSR"
INTERVAL_SEC = 1  # an SOS waits at most about a second here
STREAM_MAXLEN = 100_000


def streamFor(topic: str) -> str:
    return "voice:sos" if topic == "sos.requested" else "voice:checkins"


# redis: a redis.asyncio.Redis, or any object with an async xadd (the tests use a fake).
async def relay(redis: Any, batch: int) -> int:
    """Send one batch, oldest first. Returns how many rows were delivered."""
    async with SessionLocal() as db, db.begin():
        if not await db.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK_KEY}):
            return 0
        rows = (
            await db.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.delivered_at.is_(None))
                .order_by(OutboxEvent.id)
                .limit(batch)
                .with_for_update(skip_locked=True)
            )
        ).all()
        sent = 0
        for row in rows:
            fields = {k: "" if v is None else str(v) for k, v in {**row.payload, "event_id": row.id}.items()}
            try:
                await redis.xadd(streamFor(row.topic), fields, maxlen=STREAM_MAXLEN, approximate=True)
            except RedisError:
                log.warning("outbox relay: redis unavailable, %d rows wait", len(rows) - sent)
                break  # keep order: nothing after a failed row goes out
            row.delivered_at = datetime.now(UTC)
            sent += 1
        return sent


async def run_forever() -> None:
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        while True:
            try:
                await relay(redis, settings.outbox_relay_batch)
            except Exception:
                log.exception("outbox relay failed")
            await asyncio.sleep(INTERVAL_SEC)
    finally:
        await redis.aclose()
