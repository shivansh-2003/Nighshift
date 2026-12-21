"""Replay protection for the internal API's writes (Idempotency-Key header)."""

from datetime import datetime

from sqlalchemy import BigInteger, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text)
    request_hash: Mapped[str] = mapped_column(Text)
    status_code: Mapped[int | None]  # null while the first request is still running
    response: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


class RateLimitHit(Base):
    """One row per rate-limited attempt, so every instance shares the same counts."""

    __tablename__ = "rate_limit_hits"
    __table_args__ = (Index("ix_rate_limit_key_hit", "key", "hit_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(Text)
    hit_at: Mapped[datetime] = mapped_column(server_default=func.now())
