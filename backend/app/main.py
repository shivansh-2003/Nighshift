import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app import observability, worker
from app.api import account, contacts, internal, journeys, voice
from app.auth import csrf_protect
from app.config import settings
from app.db import SessionLocal
from app.errors import DomainError, VersionConflict, problem_handler
from app.schemas import Journey
from app.voice import session as voice_session


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    observability.setup()
    task = asyncio.create_task(worker.run_forever()) if settings.run_worker else None
    yield
    voice_session.accepting = False  # deploy draining: refuse new voice sessions, let open ones finish
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    observability.shutdown()  # flush buffered traces


app = FastAPI(title="NightShift", version="0.1.0", lifespan=lifespan)

v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(csrf_protect)])
for module in (account, contacts, journeys, voice):
    v1.include_router(module.router)
app.include_router(v1)
app.include_router(internal.router)
app.include_router(voice_session.router)
app.add_exception_handler(DomainError, problem_handler)


@app.exception_handler(VersionConflict)
async def version_conflict(request: Request, exc: VersionConflict) -> JSONResponse:
    exc.extra["journey"] = Journey.model_validate(exc.journey).model_dump(mode="json")
    return await problem_handler(request, exc)


@app.get("/healthz", tags=["health"])
async def healthz() -> dict:
    return {"ok": True}


@app.get("/readyz", tags=["health"])
async def readyz() -> dict:
    async with SessionLocal() as db:
        await db.execute(text("SELECT 1"))
    return {"ok": True}
