"""WS /ws/twilio: the audio of every call this process holds."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import WebSocket
from loguru import logger
from pipecat.runner.types import WebSocketRunnerArguments
from pipecat.runner.utils import create_transport

from audio.pipeline import AudioHooks, session_log
from call import CheckInCall, ContactCall
from dialer.api import NightShiftApi
from dialer.line import openStream
from dialer.store import DialStore


@dataclass
class PhoneStream:
    host: str
    authToken: str
    store: DialStore
    api: NightShiftApi
    live: dict[str, Any]  # dialId -> call, once its pipeline runs. ponytail: this process only, pub/sub when several
    finish: Callable[[str], Awaitable[None]]
    logs: Path

    async def open(self, websocket: WebSocket) -> None:
        opened = await openStream(websocket, self.host, self.authToken)
        if not opened:
            logger.warning("[STREAM] refused: no valid Twilio signature")
            return
        callSid, parameters = opened
        dialId = parameters.get("dial_id", "")
        if not await self.store.takeToken(dialId, parameters.get("token", "")):
            logger.warning("[STREAM] refused: wrong or used token")
            await websocket.close(1008)
            return
        await self.store.advance(dialId, "streaming", streamed="1", call_sid=callSid)
        try:
            with session_log(self.logs, prefix="phone") as log:
                call = await self.join(dialId, callSid, log)
                transport = await create_transport(WebSocketRunnerArguments(websocket), call.audio.transport_params())
                await call.run(transport)
        finally:
            self.live.pop(dialId, None)
            await self.finish(dialId)  # if Twilio already said the call ended, it was waiting for this

    async def join(self, dialId: str, callSid: str, log: Any) -> CheckInCall | ContactCall:
        """The conversation for this dial, from a fresh call-context."""
        dial = await self.store.get(dialId)
        journeyId = dial["journey_id"]
        context = await self.api.callContext(journeyId)

        async def write(effect: dict[str, Any]) -> None:
            if result := effect["data"].get("result"):  # first, for the finaliser: the next line may fail
                await self.store.note(dialId, agent_result=result)
            if effect["kind"] != "checkin_result":  # the finaliser posts that one, as the outcome
                await self.api.event(journeyId, callSid, **effect)

        async def onCallStart() -> None:
            self.live[dialId] = call
            if answeredBy := (await self.store.get(dialId)).get("answered_by"):  # known before the stream opened
                await call.audio.on_amd_result(answeredBy)
            if call.facts.resolution:  # it was settled while the phone rang
                await call.journeyChanged(context)

        shared = {
            "callId": callSid,
            "transport": "twilio",
            "onEffect": write,
            "hooks": AudioHooks(on_call_start=onCallStart),
            "log": log,
        }
        if dial["purpose"] == "checkin":
            call = CheckInCall(context, **shared)
        else:
            escalation = {"reason": dial["reason"], "smsSentAt": dial.get("sms_at") or None}
            call = ContactCall(context, escalation=escalation, **shared)
        return call
