import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text

from app import relay, sender, worker
from app.api import account, contacts, internal, journeys, public, voice, webhooks
from app.api.internal import service_auth
from app.core import logs, metrics, observability
from app.core.auth import csrf_protect
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.errors import DomainError, VersionConflict, problem_handler
from app.domain import ops
from app.schemas import Journey
from app.voice import session as voice_session


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    observability.setup()
    loops = [worker.run_forever(), sender.run_forever()] if settings.run_worker else []
    if settings.outbox_relay_enabled and settings.redis_url:
        loops.append(relay.run_forever())
    tasks = [asyncio.create_task(loop) for loop in loops]
    yield
    voice_session.accepting = False  # deploy draining: refuse new voice sessions, let open ones finish
    for task in tasks:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    observability.shutdown()  # flush buffered traces


def build(*, servePublic: bool = True, serveInternal: bool = True) -> FastAPI:
    """One codebase, two deployments: the public API (browser) and the private internal API (voice service).
    A route group that isn't served doesn't exist, so it answers 404 on the wrong hostname."""
    logs.setup()
    app = FastAPI(title="NightShift", version="0.1.0", lifespan=lifespan)
    app.add_middleware(logs.RequestIdMiddleware)
    if servePublic:
        v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(csrf_protect)])
        for module in (account, contacts, journeys, voice, public, webhooks):
            v1.include_router(module.router)
        app.include_router(v1)
        app.include_router(voice_session.router)
    if serveInternal:
        app.include_router(internal.router)
    app.add_exception_handler(DomainError, problem_handler)

    @app.exception_handler(VersionConflict)
    async def versionConflict(request: Request, exc: VersionConflict) -> JSONResponse:
        exc.extra["journey"] = Journey.model_validate(exc.journey).model_dump(mode="json")
        return await problem_handler(request, exc)

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict:
        return {"ok": True}

    @app.get("/readyz", tags=["health"])
    async def readyz() -> JSONResponse:
        async with SessionLocal() as db:
            await db.execute(text("SELECT 1"))
            lag = await ops.outbox_lag(db)
        age = metrics.tickAge()
        # A scheduler that stopped means no calls are ever announced: that is "not ready".
        stalled = settings.run_worker and (age or time.time() - metrics.started) > 3 * worker.TICK_SEC + 30
        body = {
            "ok": not stalled,
            "worker_last_tick_sec": None if age is None else round(age, 1),
            "outbox": lag,
        }
        return JSONResponse(body, status_code=503 if stalled else 200)

    @app.get(
        "/metrics", tags=["health"], dependencies=[Depends(service_auth)], response_class=PlainTextResponse
    )
    async def prometheus() -> str:
        async with SessionLocal() as db:
            lag = await ops.outbox_lag(db)
        lines = [
            f"nightshift_outbox_undelivered {lag['undelivered']}",
            f"nightshift_outbox_oldest_undelivered_seconds {lag['oldest_sec']}",
            f"nightshift_sos_oldest_undelivered_seconds {lag['oldest_sos_sec']}",
            f"nightshift_worker_last_tick_seconds {metrics.tickAge() or -1}",
            *(f"nightshift_{name}_total {n}" for name, n in sorted(metrics.counters.items())),
        ]
        return "\n".join(lines) + "\n"

    return app


app = build(servePublic=settings.serve_public, serveInternal=settings.serve_internal)
