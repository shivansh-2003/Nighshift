"""Idempotency-Key storage. A key is claimed before the request runs, so two concurrent requests with
the same key can't both execute, and a stored 2xx response is replayed on a repeat."""

from datetime import timedelta
from typing import Literal

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.journeys import now
from app.models import IdempotencyKey

RETENTION = timedelta(hours=24)
Claim = Literal["new", "replay", "mismatch", "running"]


async def claim(
    db: AsyncSession, key: str, endpoint: str, requestHash: str
) -> tuple[Claim, IdempotencyKey | None]:
    inserted = await db.scalar(
        insert(IdempotencyKey)
        .values(key=key, endpoint=endpoint, request_hash=requestHash)
        .on_conflict_do_nothing()
        .returning(IdempotencyKey.key)
    )
    if inserted:
        return "new", None
    row = await db.scalar(select(IdempotencyKey).where(IdempotencyKey.key == key))
    if row is None:  # purged between the two statements: treat as first sight
        return await claim(db, key, endpoint, requestHash)
    if (row.endpoint, row.request_hash) != (endpoint, requestHash):
        return "mismatch", row
    return ("replay" if row.status_code is not None else "running"), row


async def finish(db: AsyncSession, key: str, statusCode: int, response: str) -> None:
    await db.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.key == key)
        .values(status_code=statusCode, response=response)
    )


async def release(db: AsyncSession, key: str) -> None:
    """The request failed: forget the key so the caller's retry runs again."""
    await db.execute(delete(IdempotencyKey).where(IdempotencyKey.key == key))


async def purge(db: AsyncSession) -> None:
    await db.execute(delete(IdempotencyKey).where(IdempotencyKey.created_at < now() - RETENTION))
