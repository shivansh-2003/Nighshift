"""What Twilio tells us about a call: its progress, and whether a person or a machine answered."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.background import BackgroundTask
from twilio.request_validator import RequestValidator

from dialer.store import DialStore

STATE_FOR = {"queued": "dialled", "initiated": "dialled", "ringing": "ringing", "in-progress": "answered"}


def webhooks(
    host: str, authToken: str, store: DialStore, live: Mapping[str, Any], finish: Callable[[str], Awaitable[None]]
) -> APIRouter:
    """`live` maps dialId to the call running in this process."""
    router, validator = APIRouter(), RequestValidator(authToken)

    async def twilioForm(request: Request) -> dict[str, str]:
        form = dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))
        url = f"https://{host}{request.url.path}"  # what Twilio signed, not the address behind the proxy
        if not validator.validate(url, form, request.headers.get("x-twilio-signature", "")):
            raise HTTPException(403)
        return form

    @router.post("/twilio/status/{dialId}")
    async def status(dialId: str, request: Request) -> Response:
        form = await twilioForm(request)
        state = STATE_FOR.get(form["CallStatus"], "ended")
        sip = {"sip_code": form["SipResponseCode"]} if form.get("SipResponseCode") else {}
        moved = await store.advance(dialId, state, call_sid=form["CallSid"], twilio_status=form["CallStatus"], **sip)
        ended = moved and state == "ended"
        return Response(status_code=204, background=BackgroundTask(finish, dialId) if ended else None)

    @router.post("/twilio/amd/{dialId}")
    async def amd(dialId: str, request: Request) -> Response:
        form = await twilioForm(request)
        await store.note(dialId, answered_by=form["AnsweredBy"])  # for a stream that hasn't opened yet
        if call := live.get(dialId):
            await call.audio.on_amd_result(form["AnsweredBy"])
        return Response(status_code=204)

    return router
