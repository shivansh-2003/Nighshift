"""Twilio tells us how a text went. No sign-in: the signature is the proof."""

import uuid
from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import APIRouter, Header, Request

from app.core import twilio
from app.core.db import DB
from app.core.errors import Forbidden
from app.domain import sms
from app.models import SmsMessage, SmsStatus

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
MEANS = {
    "sent": SmsStatus.sent,
    "delivered": SmsStatus.delivered,
    "undelivered": SmsStatus.failed,
    "failed": SmsStatus.failed,
}


@router.post("/twilio/sms", status_code=204)
async def sms_status(
    id: uuid.UUID, request: Request, db: DB, x_twilio_signature: Annotated[str, Header()] = ""
) -> None:
    form = dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))
    if not twilio.is_signed(f"{request.url.path}?{request.url.query}", form, x_twilio_signature):
        raise Forbidden("Not signed by Twilio.")
    status = MEANS.get(form.get("MessageStatus", ""))
    m = await db.get(SmsMessage, id, with_for_update=True) if status else None
    if status and m:
        await sms.advance(db, m, status, form.get("ErrorCode"))
