"""Periodic work every 30 s: start due journeys, expire drafts and proposals, release stale leases,
announce due check-ins (checkin.due).

State lives in Postgres (no in-memory timers); an advisory lock means only one instance runs a tick.
"""

import asyncio
import logging
import time

from sqlalchemy import text

from app.core import metrics
from app.core.auth import purge_rate_limits
from app.core.db import SessionLocal
from app.domain import changes, checkins, consent, idempotency, journeys, ops, retention

log = logging.getLogger(__name__)
TICK_SEC = 30
LOCK_KEY = 0x4E5348  # "NSH"
SOS_ALERT_SEC = 30
HOUSEKEEPING_SEC = 3600
lastHousekeeping = 0.0


async def tick() -> None:
    global lastHousekeeping
    async with SessionLocal() as db, db.begin():
        if not await db.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK_KEY}):
            metrics.tickDone()  # another instance is running the tick: this one is healthy
            return
        await journeys.start_due_journeys(db)
        await journeys.expire_drafts(db)
        await changes.expire_proposals(db)
        await consent.expire(db)
        await checkins.release_expired_leases(db)
        await checkins.fail_stuck(db)
        await checkins.emit_due(db)
        await idempotency.purge(db)
        if time.monotonic() - lastHousekeeping > HOUSEKEEPING_SEC:
            await retention.purge(db)
            await purge_rate_limits(db)
            lastHousekeeping = time.monotonic()
        lag = await ops.outbox_lag(db)
    metrics.tickDone()
    if lag["oldest_sos_sec"] > SOS_ALERT_SEC:  # safety-critical: the voice service hasn't been told
        log.error("sos.requested undelivered for %.0f s (Redis down or relay stopped)", lag["oldest_sos_sec"])


async def run_forever() -> None:
    while True:
        try:
            await tick()
        except Exception:
            log.exception("worker tick failed")
        await asyncio.sleep(TICK_SEC)
