"""The web app's /internal/v1, as the voice service uses it."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from typing import Any

import httpx

TRIES = 4
LEASE_S = 60


class Refused(Exception):
    """409 or 422: already recorded, taken by someone else, or not allowed any more. Sending it again won't help."""


class Gone(Refused):
    """The journey or check-in no longer exists, or there is nobody to call for it."""


@dataclass
class NightShiftApi:
    """Safe to retry: every POST carries a key that makes a repeat a no-op, except escalate, which already is one."""

    baseUrl: str
    token: str
    transport: httpx.AsyncBaseTransport | None = None
    wait: float = 0.5

    @cached_property
    def http(self) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self.token}"}
        return httpx.AsyncClient(
            base_url=self.baseUrl.rstrip("/"), headers=headers, timeout=5, transport=self.transport
        )

    async def send(self, method: str, path: str, *, key: str | None = None, **kwargs: Any) -> Any:
        headers = {"Idempotency-Key": key} if key else {}
        problem = ""
        for attempt in range(TRIES):
            if attempt:
                await asyncio.sleep(self.wait * 2**attempt)
            try:
                response = await self.http.request(method, path, headers=headers, **kwargs)
            except httpx.TransportError as error:
                problem = type(error).__name__
                continue
            problem = f"{response.status_code} {response.text[:200]}"
            # "Still running": our first try timed out here but not there. Ask again until it settles.
            if response.status_code >= 500 or response.status_code == 429 or "still running" in response.text:
                continue
            if response.status_code == 404:
                raise Gone(problem)
            if response.status_code in (409, 422):
                raise Refused(problem)
            response.raise_for_status()
            return response.json() if response.content else None
        raise RuntimeError(f"{method} {path} failed {TRIES} times: {problem}")

    async def due(self) -> list[dict]:
        return await self.send("GET", "/checkins/due", params={"before": datetime.now(UTC).isoformat()})

    async def callContext(self, journeyId: str) -> dict:
        try:
            return await self.send("GET", f"/journeys/{journeyId}/call-context")
        except Refused as error:  # a draft or a journey without a contact
            raise Gone(str(error)) from error

    async def claim(self, checkInId: str, workerId: str) -> dict:
        # A new key each time: a key built from the check-in would replay yesterday's "yes" to today's claim.
        body = {"worker_id": workerId, "lease_sec": LEASE_S}
        return await self.send("POST", f"/checkins/{checkInId}/claim", key=str(uuid.uuid4()), json=body)

    async def started(self, checkInId: str, callSid: str) -> None:
        await self.send("POST", f"/checkins/{checkInId}/started", key=f"{callSid}:started", json={"call_sid": callSid})

    async def outcome(self, checkInId: str, key: str, **body: Any) -> None:
        await self.send("POST", f"/checkins/{checkInId}/outcome", key=f"{key}:outcome", json=body)

    async def escalate(self, journeyId: str, reason: str) -> None:
        # No key: a key left "running" by a crash would block the escalation for a day.
        await self.send("POST", f"/journeys/{journeyId}/escalate", json={"reason": reason})

    async def event(self, journeyId: str, key: str, kind: str, summary: str, data: dict | None = None) -> None:
        body = {"kind": kind, "summary": summary, "data": data or {}, "provenance": "system_generated"}
        await self.send("POST", f"/journeys/{journeyId}/events", key=f"{key}:{kind}", json=body)
