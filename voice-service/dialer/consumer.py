"""What starts a call: events from the web app, over Redis Streams."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from loguru import logger
from redis.exceptions import ResponseError

from dialer.api import Gone, NightShiftApi
from dialer.checkins import CheckIns
from dialer.escalate import Escalation
from dialer.store import KEEP_S, DialStore

GROUP = "voice-workers"
SOS, CHECKINS = "voice:sos", "voice:checkins"
JOURNEY_CHANGED = ("journey.updated", "journey.cancelled", "checkins.rescheduled")


@dataclass
class Consumer:
    """One per stream, each in its own loop, so an SOS never waits behind a queue of check-ins."""

    redis: Any
    stream: str
    workerId: str
    handle: Callable[[dict[str, str]], Awaitable[None]]

    async def prepare(self) -> None:
        try:
            await self.redis.xgroup_create(self.stream, GROUP, id="0", mkstream=True)
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):  # already there
                raise

    async def once(self, block: int | None = 2000) -> None:
        # First, what a worker read but never finished: a crash, or an event that failed a minute ago.
        idle = await self.redis.xautoclaim(self.stream, GROUP, self.workerId, min_idle_time=60_000, count=10)
        await self.process(idle[1])
        fresh = await self.redis.xreadgroup(GROUP, self.workerId, {self.stream: ">"}, count=10, block=block)
        for stream in fresh:
            await self.process(stream[1])

    async def process(self, entries: list[tuple[str, dict[str, str]]]) -> None:
        for entryId, event in entries:
            seen = f"seen:{event['event_id']}"
            if not await self.redis.exists(seen):
                try:
                    await self.handle(event)
                except Gone as error:
                    logger.warning(f"[EVENT] {event['event_id']} dropped: {error}")
                except Exception:  # not acknowledged, so it comes back
                    logger.exception(f"[EVENT] {event['event_id']} failed")
                    continue
                await self.redis.set(seen, 1, ex=KEEP_S)  # after the work: a crash before it must not lose the event
            await self.redis.xack(self.stream, GROUP, entryId)


@dataclass
class Triggers:
    """What each event leads to."""

    api: NightShiftApi
    checkIns: CheckIns
    escalation: Escalation
    live: Mapping[str, Any]

    async def handle(self, event: dict[str, str]) -> None:
        journeyId = event["journey_id"]
        if event["type"] == "checkin.due":
            await self.checkIns.call(event["check_in_id"], journeyId)
        elif event["type"] == "sos.requested":
            await self.escalation.sos(journeyId)
        elif event["type"] in JOURNEY_CHANGED:
            for call in [c for c in self.live.values() if c.facts.journeyId == journeyId]:
                await call.journeyChanged(await self.api.callContext(journeyId))


async def catchUp(store: DialStore, openSet: str, handle: Callable[[str], Awaitable[None]]) -> None:
    """Handle every open record that is due for a look. One that fails is tried again and doesn't stop the others."""
    for key in await store.due(openSet):
        try:
            await handle(key)
        except Gone as error:
            logger.warning(f"[OPEN] {key} dropped: {error}")
            await store.drop(openSet, key)
        except Exception:
            logger.exception(f"[OPEN] {key} failed")


async def forever(step: Callable[[], Awaitable[None]], pause: float = 0) -> None:
    while True:
        try:
            await step()
        except Exception:
            logger.exception("[LOOP] step failed")
            await asyncio.sleep(1)
        await asyncio.sleep(pause)
