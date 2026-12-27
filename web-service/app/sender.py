"""Sends the queued texts. Its own loop, because an SOS can't wait for the worker's 30-second tick, and it
needs neither Redis nor the voice service."""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core import twilio
from app.core.db import SessionLocal
from app.domain import sms
from app.models import SmsMessage, SmsStatus

log = logging.getLogger(__name__)
INTERVAL_SEC = 1
BATCH = 10
RETRY_SEC = (1, 2, 4, 8, 16)
# A text still "sending" after this was cut off by a crash and goes out again. Twice is better than never.
STUCK = timedelta(seconds=60)
Send = Callable[[str, str, uuid.UUID], Awaitable[str]]  # (to, body, message id) -> Twilio's id


async def claim() -> list[uuid.UUID]:
    """Take the texts that are due, alerts first. Safe with several instances: a row is taken once."""
    t = datetime.now(UTC)
    async with SessionLocal() as db, db.begin():
        rows = (
            await db.scalars(
                select(SmsMessage)
                .where(
                    SmsMessage.status.in_((SmsStatus.queued, SmsStatus.sending)),
                    SmsMessage.next_attempt_at <= t,
                )
                .order_by(SmsMessage.alert_id.is_(None), SmsMessage.created_at)
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for m in rows:
            m.status, m.attempts, m.next_attempt_at = SmsStatus.sending, m.attempts + 1, t + STUCK
        return [m.id for m in rows]


async def deliver(messageId: uuid.UUID, send: Send) -> None:
    """Word it and send it outside any transaction, then save how it went."""
    status, error, sid, retry = SmsStatus.sent, None, None, False
    try:
        async with SessionLocal() as db:
            m = await db.get_one(SmsMessage, messageId)
            body = await sms.render(db, m)
        if body is None:
            status = SmsStatus.cancelled
        else:
            sid = await send(m.to_e164, body, messageId)
    except twilio.Refused as e:
        status, error = SmsStatus.failed, str(e)
    except Exception as e:  # Twilio is unavailable, or we have a bug: either way, try again before giving up
        if not isinstance(e, twilio.Unavailable):
            log.exception("text %s failed", messageId)
        status, error, retry = SmsStatus.failed, str(e)[:100] or type(e).__name__, True

    async with SessionLocal() as db, db.begin():
        m = await db.get_one(SmsMessage, messageId, with_for_update=True)
        m.provider_sid = sid or m.provider_sid
        if retry and m.status == SmsStatus.sending and m.attempts <= len(RETRY_SEC):
            m.status, m.error_code = SmsStatus.queued, error
            m.next_attempt_at = datetime.now(UTC) + timedelta(seconds=RETRY_SEC[m.attempts - 1])
            return
        await sms.advance(db, m, status, error)
    if status == SmsStatus.failed:
        log.error("text %s (%s) was not sent: %s", messageId, m.kind, error)


async def once(send: Send = twilio.send) -> int:
    ids = await claim()
    await asyncio.gather(*(deliver(i, send) for i in ids))
    return len(ids)


async def run_forever() -> None:
    while True:
        try:
            await once()
        except Exception:
            log.exception("sending texts failed")
        await asyncio.sleep(INTERVAL_SEC)
