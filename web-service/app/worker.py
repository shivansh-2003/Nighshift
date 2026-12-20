"""Periodic work every 30 s: start due journeys, expire drafts and proposals, release stale leases,
announce due check-ins (checkin.due).

State lives in Postgres (no in-memory timers); an advisory lock means only one instance runs a tick.
"""

import asyncio
import logging

from sqlalchemy import text

from app.core.db import SessionLocal
from app.domain import changes, checkins, journeys

log = logging.getLogger(__name__)
TICK_SEC = 30
LOCK_KEY = 0x4E5348  # "NSH"


async def tick() -> None:
    async with SessionLocal() as db, db.begin():
        if not await db.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK_KEY}):
            return
        await journeys.start_due_journeys(db)
        await journeys.expire_drafts(db)
        await changes.expire_proposals(db)
        await checkins.release_expired_leases(db)
        await checkins.emit_due(db)


async def run_forever() -> None:
    while True:
        try:
            await tick()
        except Exception:
            log.exception("worker tick failed")
        await asyncio.sleep(TICK_SEC)
