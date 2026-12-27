"""Twilio's Messages API: send one text, and check that a delivery result really comes from Twilio."""

import base64
import hashlib
import hmac
import logging
import uuid

import httpx

from app.core.config import settings

log = logging.getLogger(__name__)
TIMEOUT_SEC = 10
CALLBACK_PATH = "/api/v1/webhooks/twilio/sms"
transport: httpx.AsyncBaseTransport | None = None  # the tests put a fake here


class Refused(Exception):
    """It will never be sent: a bad or blocked number, or our own settings. The message is the error code."""


class Unavailable(Exception):
    """It may work in a moment. The text may even have gone out: a lost reply looks the same."""


def may_text(to: str) -> bool:
    listed = {n.strip() for n in settings.sms_allowlist.split(",") if n.strip()}
    return to in listed or (settings.app_env == "production" and not listed)


async def send(to: str, body: str, messageId: uuid.UUID) -> str:
    """Twilio's id for the text, or "" when there is no Twilio and it was only logged."""
    local = settings.app_env == "local"
    sid, key = settings.twilio_account_sid, (settings.twilio_api_key, settings.twilio_api_secret)
    auth = key if all(key) else (sid, settings.twilio_auth_token)
    if not (sid and all(auth) and settings.twilio_from_number):
        if not local:
            raise Refused("not_configured")
        log.info("text (Twilio isn't set up, so it is only logged): %s", body)
        return ""
    if not may_text(to):
        if local:
            log.info("text (the number isn't on SMS_ALLOWLIST, so it isn't sent): %s", body)
        raise Refused("not_allowlisted")
    form = {"To": to, "From": settings.twilio_from_number, "Body": body}
    if settings.public_api_base.startswith("https://"):  # Twilio rejects an address it can't reach
        form["StatusCallback"] = f"{settings.public_api_base.rstrip('/')}{CALLBACK_PATH}?id={messageId}"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SEC, transport=transport) as client:
            r = await client.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                data=form,
                auth=auth,
            )
    except httpx.HTTPError as e:
        raise Unavailable(type(e).__name__) from e
    if r.status_code == 429 or r.status_code >= 500:
        raise Unavailable(str(r.status_code))
    reply = r.json()
    if r.is_error:
        raise Refused(str(reply.get("code") or r.status_code))
    return reply["sid"]


def is_signed(pathAndQuery: str, form: dict[str, str], signature: str) -> bool:
    """https://www.twilio.com/docs/usage/security: HMAC-SHA1 of the address and the sorted form fields."""
    if not settings.twilio_auth_token:
        return False
    signed = settings.public_api_base.rstrip("/") + pathAndQuery
    signed += "".join(k + v for k, v in sorted(form.items()))
    digest = hmac.new(settings.twilio_auth_token.encode(), signed.encode(), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(digest), signature.encode())
