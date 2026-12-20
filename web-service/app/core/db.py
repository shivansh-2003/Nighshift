from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models import Base

_url, _connect_args = settings.database
# pre_ping: Neon suspends idle computes and drops their connections.
# ponytail: use Neon's direct (non-pooled) URL; one instance's pool fits well under its connection
# limit. Switch to the -pooler URL (and unique prepared-statement names) when running many instances.
engine = create_async_engine(_url, connect_args=_connect_args, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def create_tables() -> None:
    """Create every table straight from the models. Tests only: the app and Neon use `alembic upgrade head`."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_session() -> AsyncIterator[AsyncSession]:
    """One transaction per request: commits on success, rolls back on any error."""
    async with SessionLocal() as session, session.begin():
        yield session


DB = Annotated[AsyncSession, Depends(get_session, scope="function")]
