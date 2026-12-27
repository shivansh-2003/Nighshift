"""Everything we ask Twilio to do: place a call exactly once, find a lost one, hang up, send a text."""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from twilio.base.exceptions import TwilioRestException
from twilio.rest import Client

from dialer.line import RING_S, streamTwiml, timeLimit
from dialer.store import DIALS, DialStore

CLOCK_SKEW_S = 30  # between us and Twilio, when looking for a call placed after our intent
BACKOFF_S = (1, 2, 4)


def isRefusal(error: TwilioRestException) -> bool:
    """Twilio said no, so nothing rang. After a 5xx or a lost reply it may have."""
    return error.status < 500 and error.status != 429


@dataclass
class Dialer:
    client: Client  # blocking, so every use goes through a thread: it would freeze the audio of live calls
    store: DialStore
    host: str
    fromNumber: str
    allowed: frozenset[str] | None = None  # numbers that may be rung or texted; None: any (production)
    maxCalls: int = 10  # check-ins only: an alert never waits for a free line

    def mayReach(self, number: str) -> bool:
        return self.allowed is None or number in self.allowed

    async def place(self, dialId: str, to: str, *, person: str, **fields: str) -> str | None:
        """Ring `to` once, however often this is called with the same dialId.

        None: busy, refused or not known yet. Never dial again on None: call this again, or let the reconciler look.
        """
        token = secrets.token_urlsafe(24)
        limit = self.maxCalls if fields["purpose"] == "checkin" else 0
        saved = await self.store.intend(dialId, token, person=person, limit=limit, **fields)
        if saved != "new":
            return await self.recover(dialId, to) if saved == "known" else None
        if not self.mayReach(to):
            return await self.refuse(dialId, "not on DIAL_ALLOWLIST")
        try:
            callSid = await self.create(dialId, token, to, fields["purpose"])
        except TwilioRestException as error:
            if isRefusal(error):
                return await self.refuse(dialId, f"Twilio error {error.code}")
            return None
        except OSError:  # no reply: it may be ringing right now
            return None
        await self.store.advance(dialId, "dialled", call_sid=callSid)
        return callSid

    async def create(self, dialId: str, token: str, to: str, purpose: str) -> str:
        callbacks = f"https://{self.host}/twilio"
        for pause in (*BACKOFF_S, 0):
            try:
                call = await asyncio.to_thread(
                    self.client.calls.create,
                    to=to,
                    from_=self.fromNumber,
                    twiml=streamTwiml(self.host, dial_id=dialId, token=token),
                    timeout=RING_S,
                    time_limit=timeLimit(purpose),
                    status_callback=f"{callbacks}/status/{dialId}",
                    status_callback_event=["initiated", "ringing", "answered", "completed"],
                    machine_detection="Enable",
                    async_amd="true",  # else the person hears silence while Twilio decides
                    async_amd_status_callback=f"{callbacks}/amd/{dialId}",
                )
                return call.sid
            except TwilioRestException as error:
                if error.status != 429 or not pause:  # 429: not placed, so asking again can't ring twice
                    raise
                await asyncio.sleep(pause)

    async def refuse(self, dialId: str, why: str) -> None:
        """No callback will ever come for this dial, so the reconciler is told to report it now."""
        logger.error(f"[DIAL] {dialId} was not placed: {why}")
        await self.store.advance(dialId, "ended", twilio_status="failed", error=why)
        await self.store.checkAgain(DIALS, f"dial:{dialId}", 0)

    async def recover(self, dialId: str, to: str) -> str | None:
        """The call SID of a dial we have a record of: from the record, else from Twilio's own list."""
        dial = await self.store.get(dialId)
        if dial.get("call_sid") or dial.get("state") != "intent":
            return dial.get("call_sid")
        since = datetime.fromtimestamp(float(dial["intent_at"]) - CLOCK_SKEW_S, UTC)
        # date_created, not start_time: a call still in Twilio's queue has no start time.
        for call in await asyncio.to_thread(self.client.calls.list, to=to, limit=20):
            if call.date_created >= since and await self.store.dialOf(call.sid) in (None, dialId):
                await self.store.advance(dialId, "dialled", call_sid=call.sid)
                return call.sid
        return None

    async def look(self, callSid: str) -> Any:
        return await asyncio.to_thread(self.client.calls(callSid).fetch)

    async def hangUp(self, callSid: str) -> None:
        try:
            await asyncio.to_thread(self.client.calls(callSid).update, status="completed")
        except TwilioRestException as error:  # usually: it is over already
            logger.warning(f"[DIAL] could not hang up {callSid}: Twilio error {error.code}")

    async def text(self, to: str, body: str) -> str | None:
        """The message SID, or None if it can't be sent. A lost reply may mean a second text, which beats none."""
        if not self.mayReach(to):
            logger.error("[SMS] not sent: the number is not on DIAL_ALLOWLIST")
            return None
        for pause in (*BACKOFF_S, 0):
            try:
                message = await asyncio.to_thread(self.client.messages.create, to=to, from_=self.fromNumber, body=body)
                return message.sid
            except (TwilioRestException, OSError) as error:
                logger.error(f"[SMS] not sent: {getattr(error, 'code', type(error).__name__)}")
                if not pause or (isinstance(error, TwilioRestException) and isRefusal(error)):
                    return None
                await asyncio.sleep(pause)
