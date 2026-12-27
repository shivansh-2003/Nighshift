"""The voice service: listens for due check-ins and SOS events, calls people, and reports what happened.

    cd voice-service
    uv run --no-project --python 3.12 --with-requirements requirements.txt python server.py

Settings are environment variables or lines in .env; see .env.example. Unless APP_ENV is "production", only numbers in
DIAL_ALLOWLIST are ever called or texted.
"""

from __future__ import annotations

import asyncio
import os
import socket
import sys
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from loguru import logger
from redis.asyncio import Redis
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client

from dialer.api import NightShiftApi
from dialer.checkins import CheckIns
from dialer.consumer import CHECKINS, SOS, Consumer, Triggers, catchUp, forever
from dialer.escalate import Escalation
from dialer.finish import Finaliser
from dialer.line import STREAM_PATH, phoneNumber, publicHost
from dialer.place import Dialer
from dialer.store import DIALS, ESCALATIONS, DialStore
from dialer.stream import PhoneStream
from dialer.webhooks import webhooks

REQUIRED = (
    "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER", "VOICE_PUBLIC_URL",
    "INTERNAL_API_URL", "INTERNAL_API_TOKEN", "REDIS_URL", "OPENAI_API_KEY", "ASSEMBLYAI_API_KEY",
)  # fmt: skip
SWEEP_S = 30
CATCH_UP_S = 15
TWILIO_TIMEOUT_S = 5
SHUTDOWN_S = 20  # for a call cut off by a restart to write its result


def allowedNumbers(env: Mapping[str, str]) -> frozenset[str] | None:
    """None: anyone. Only production may call anyone, and even there a list, if given, is obeyed."""
    listed = frozenset(phoneNumber(n) for n in env.get("DIAL_ALLOWLIST", "").split(",") if n.strip())
    return None if env.get("APP_ENV") == "production" and not listed else listed


class VoiceService:
    """Everything one process runs, put together."""

    def __init__(self, env: Mapping[str, str], redis: Any, client: Any, api: NightShiftApi) -> None:
        host, authToken = publicHost(env["VOICE_PUBLIC_URL"]), env["TWILIO_AUTH_TOKEN"]
        workerId = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self.redis, self.api = redis, api
        self.live: dict[str, Any] = {}
        self.store = DialStore(redis)
        self.dialer = Dialer(
            client=client,
            store=self.store,
            host=host,
            fromNumber=env["TWILIO_FROM_NUMBER"],
            allowed=allowedNumbers(env),
            maxCalls=int(env.get("MAX_CONCURRENT_CALLS") or 10),
        )
        self.escalation = Escalation(self.store, api, self.dialer)
        self.checkIns = CheckIns(api, self.store, self.dialer, self.escalation, workerId)
        self.finaliser = Finaliser(self.store, api, self.dialer, self.checkIns, self.escalation)
        triggers = Triggers(api, self.checkIns, self.escalation, self.live)
        self.consumers = [Consumer(redis, stream, workerId, triggers.handle) for stream in (SOS, CHECKINS)]

        logs = Path(__file__).with_name("logs")
        self.stream = PhoneStream(host, authToken, self.store, api, self.live, self.finaliser.finish, logs)
        self.app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=self.lifespan)
        self.app.get("/health")(self.health)
        self.app.include_router(webhooks(host, authToken, self.store, self.live, self.finaliser.finish))
        self.app.websocket(STREAM_PATH)(self.stream.open)

    async def health(self) -> dict[str, bool]:
        return {"redis": bool(await self.redis.ping())}

    async def catchUp(self) -> None:
        """Whatever a crash or a lost callback left unfinished."""
        await catchUp(self.store, DIALS, self.finaliser.reconcile)
        await catchUp(self.store, ESCALATIONS, self.escalation.resume)

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        for consumer in self.consumers:
            await consumer.prepare()
        steps = [
            *(forever(consumer.once) for consumer in self.consumers),
            forever(self.checkIns.sweep, SWEEP_S),
            forever(self.catchUp, CATCH_UP_S),
        ]
        loops = [asyncio.create_task(step) for step in steps]
        try:
            yield
        finally:
            for loop in loops:
                loop.cancel()
            await asyncio.gather(*loops, return_exceptions=True)
            await self.api.http.aclose()
            await self.redis.aclose()


def main() -> None:
    load_dotenv()
    env = os.environ
    logger.remove()
    logger.add(sys.stderr, level=env.get("LOG_LEVEL", "INFO"), diagnose=False)  # tracebacks without phone numbers
    if missing := [name for name in REQUIRED if not env.get(name)]:
        sys.exit(f"Missing settings: {', '.join(missing)}. See .env.example.")
    service = VoiceService(
        env,
        redis=Redis.from_url(env["REDIS_URL"], decode_responses=True),
        client=Client(
            env["TWILIO_ACCOUNT_SID"],
            env["TWILIO_AUTH_TOKEN"],
            http_client=TwilioHttpClient(timeout=TWILIO_TIMEOUT_S),
        ),
        api=NightShiftApi(env["INTERNAL_API_URL"], env["INTERNAL_API_TOKEN"]),
    )
    port = int(env.get("PORT") or 7860)
    uvicorn.run(service.app, host="0.0.0.0", port=port, timeout_graceful_shutdown=SHUTDOWN_S)


if __name__ == "__main__":
    main()
