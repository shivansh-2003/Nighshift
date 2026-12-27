"""Writes what the call did to the journey log: POST /internal/v1/journeys/{id}/events."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from loguru import logger


class EventWriter:
    """Pass as LangGraphLLMService(onEffect=...). Safe to retry: the key makes a repeat a no-op on the server."""

    def __init__(
        self,
        baseUrl: str,
        token: str,
        callId: str,
        journeyId: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        wait: float = 0.5,
    ) -> None:
        self.url = f"{baseUrl.rstrip('/')}/journeys/{journeyId}/events"
        self.headers = {"Authorization": f"Bearer {token}"}
        self.callId = callId
        self.transport = transport
        self.wait = wait

    async def __call__(self, effect: dict[str, Any]) -> None:
        kind = effect["kind"]
        body = {**effect, "provenance": "system_generated"}
        headers = {**self.headers, "Idempotency-Key": f"{self.callId}:{kind}"}
        async with httpx.AsyncClient(timeout=2, transport=self.transport) as client:
            for attempt in range(3):
                try:
                    response = await client.post(self.url, json=body, headers=headers)
                    # 409: our first try timed out here but is still running there. Ask again until it settles.
                    if response.status_code < 500 and response.status_code not in (409, 429):
                        response.raise_for_status()
                        return
                except httpx.TransportError as error:
                    logger.warning(f"[AGENT] write-back attempt {attempt + 1}: {type(error).__name__}")
                await asyncio.sleep(self.wait)
        raise RuntimeError(f"{kind} was not written after 3 attempts")
