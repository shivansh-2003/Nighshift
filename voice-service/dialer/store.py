"""What the dialer must remember across a crash, in Redis. No phone numbers and no transcripts."""

from __future__ import annotations

import hashlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

from audio.settings.presets import PURPOSE_PRESETS

STATES = ("intent", "dialled", "ringing", "answered", "streaming", "ended", "written")
DIALS, ESCALATIONS, LIVE = "dials:open", "escs:open", "calls:live"
KEEP_S = 24 * 3600
RECHECK_S = 30  # longer than one calls.create with its retries, so a dial still being placed is never called lost
LONGEST_CALL_S = max(int(p.get("max_call_duration_s", 0)) for p in PURPOSE_PRESETS.values()) + 180

# Each check and the write that depends on it are one step, or two workers could both pass the check.
INTEND = """
if redis.call('EXISTS', KEYS[1]) == 1 then return 'known' end
redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', ARGV[2])
if redis.call('ZSCORE', KEYS[3], ARGV[1]) then return 'busy' end
if tonumber(ARGV[4]) > 0 and redis.call('ZCARD', KEYS[3]) >= tonumber(ARGV[4]) then return 'busy' end
redis.call('ZADD', KEYS[3], ARGV[3], ARGV[1])
redis.call('ZADD', KEYS[2], ARGV[5], KEYS[1])
redis.call('HSET', KEYS[1], unpack(ARGV, 6))
return 'new'"""
ADVANCE = """
if tonumber(ARGV[1]) <= tonumber(redis.call('HGET', KEYS[1], 'rank') or 99) then return 0 end
redis.call('HSET', KEYS[1], 'rank', ARGV[1], unpack(ARGV, 2))
return 1"""
TAKE_TOKEN = """
if redis.call('HGET', KEYS[1], 'token_hash') ~= ARGV[1] then return 0 end
redis.call('HDEL', KEYS[1], 'token_hash')
return 1"""


def hashed(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def flat(fields: dict[str, Any]) -> list[Any]:
    return [item for pair in fields.items() for item in pair]


@dataclass
class DialStore:
    """dial:{dialId} is one intended call. It stays in dials:open until its result is written."""

    redis: Any  # redis.asyncio.Redis(decode_responses=True)

    async def intend(
        self, dialId: str, token: str, *, person: str, limit: int, **fields: str
    ) -> Literal["new", "known", "busy"]:
        """Save the intent before dialling. "busy": they are on a call, or `limit` calls are live (0: no limit)."""
        now = time.time()
        record = {"state": "intent", "rank": 0, "intent_at": now, "token_hash": hashed(token), "person": person}
        numbers = [now, now + LONGEST_CALL_S, limit, now + RECHECK_S]
        return await self.redis.eval(
            INTEND, 3, f"dial:{dialId}", DIALS, LIVE, person, *numbers, *flat({**record, **fields})
        )

    async def advance(self, dialId: str, state: str, **fields: str) -> bool:
        """Forward only, so late, repeated and out-of-order callbacks change nothing."""
        if state == "ended":
            fields["ended_at"] = str(time.time())
        if callSid := fields.get("call_sid"):  # lets a lost dial tell its own call from another dial's
            await self.redis.set(f"call:{callSid}", dialId, ex=KEEP_S, nx=True)
        values = flat({"state": state, **fields})
        return bool(await self.redis.eval(ADVANCE, 1, f"dial:{dialId}", STATES.index(state), *values))

    async def note(self, dialId: str, **fields: str) -> None:
        if await self.redis.exists(f"dial:{dialId}"):
            await self.redis.hset(f"dial:{dialId}", mapping=fields)

    async def takeToken(self, dialId: str, token: str) -> bool:
        return bool(await self.redis.eval(TAKE_TOKEN, 1, f"dial:{dialId}", hashed(token)))

    async def get(self, dialId: str) -> dict[str, str]:
        return await self.redis.hgetall(f"dial:{dialId}")

    async def dialOf(self, callSid: str) -> str | None:
        return await self.redis.get(f"call:{callSid}")

    async def close(self, dialId: str, *, forget: bool = False) -> None:
        """The result is written; or `forget`: the call never existed, so the same dial may be placed again."""
        key = f"dial:{dialId}"
        person = await self.redis.hget(key, "person")
        await self.advance(dialId, "written")
        await self.redis.zrem(LIVE, person or "")
        await (self.redis.delete(key) if forget else self.redis.expire(key, KEEP_S))
        await self.redis.zrem(DIALS, key)

    async def checkAgain(self, openSet: str, key: str, seconds: float) -> None:
        await self.redis.zadd(openSet, {key: time.time() + seconds})

    async def due(self, openSet: str) -> list[str]:
        """Open records to look at now. Each is put off first, so a crash or a failure only delays the next look."""
        keys = await self.redis.zrangebyscore(openSet, 0, time.time())
        for key in keys:
            await self.checkAgain(openSet, key, RECHECK_S)
        return keys

    async def drop(self, openSet: str, key: str) -> None:
        await self.redis.expire(key, KEEP_S)
        await self.redis.zrem(openSet, key)

    @asynccontextmanager
    async def only(self, name: str) -> AsyncIterator[bool]:
        """True for one holder at a time; the others get False and leave it alone. Frees itself after a crash."""
        lock = self.redis.lock(f"lock:{name}", timeout=120)
        mine = await lock.acquire(blocking=False)
        try:
            yield mine
        finally:
            if mine and await lock.owned():
                await lock.release()
