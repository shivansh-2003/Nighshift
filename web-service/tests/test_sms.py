"""The text queue: signed links, sending, retries, delivery results, and verifying the traveller's phone."""

import base64
import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app import sender
from app.core import links, twilio
from app.core.config import Settings, settings
from app.core.db import SessionLocal
from app.models import SmsCode, SmsMessage
from tests.conftest import client

MINE = "+919812345678"


def test_links_open_only_what_they_were_made_for():
    rowId = uuid.uuid4()
    token = links.token("invite", rowId)
    assert links.read("invite", token) == rowId
    assert links.read("alert", token) is None  # another page's link
    assert links.read("invite", ("A" if token[0] != "A" else "B") + token[1:]) is None  # altered
    for junk in ("", "x", "é" * 43, "!" * 43, token + "AAAA"):
        assert links.read("invite", junk) is None
    assert len(links.code(rowId)) == 6 and links.code(rowId).isdigit()


def test_outside_local_the_link_secret_must_be_set():
    strict = {"app_env": "production", "jwt_secret": "x" * 32, "internal_api_tokens": "real"}
    with pytest.raises(ValueError, match="LINK_SECRET"):
        Settings(**strict, link_secret="change-me")
    Settings(**strict, link_secret="change-me", serve_public=False)  # the internal service makes no links
    Settings(**strict, link_secret="y" * 32)


async def askForCode(asha: httpx.AsyncClient, phone: str = MINE) -> httpx.Response:
    await asha.patch("/api/v1/me/profile", json={"phone_e164": phone})
    return await asha.post("/api/v1/me/phone/code")


async def message() -> SmsMessage:
    async with SessionLocal() as db:
        return (await db.scalars(select(SmsMessage))).one()


async def due() -> None:
    async with SessionLocal() as db, db.begin():
        await db.execute(update(SmsMessage).values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1)))


async def test_the_traveller_verifies_their_phone(asha, texts):
    assert (await askForCode(asha)).status_code == 204
    [(to, body)] = await texts.flush()
    code = next(w for w in body.replace(".", "").split() if w.isdigit() and len(w) == 6)
    assert to == MINE and (await message()).status == "sent"

    wrong = "000000" if code != "000000" else "111111"
    assert (await asha.post("/api/v1/me/phone/verify", json={"code": wrong})).status_code == 422
    r = await asha.post("/api/v1/me/phone/verify", json={"code": code})
    assert r.status_code == 200 and r.json()["phone_verified_at"]
    assert (await asha.post("/api/v1/me/phone/verify", json={"code": code})).status_code == 422  # once only


async def test_five_wrong_codes_lock_the_code(asha, texts):
    await askForCode(asha)
    await texts.flush()
    async with SessionLocal() as db:
        code = links.code((await db.scalars(select(SmsCode))).one().id)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        await asha.post("/api/v1/me/phone/verify", json={"code": wrong})
    assert (await asha.post("/api/v1/me/phone/verify", json={"code": code})).status_code == 422
    assert (await asha.get("/api/v1/auth/me")).json()["phone_verified_at"] is None


async def test_codes_expire_belong_to_one_number_and_are_limited(asha, texts):
    await askForCode(asha)
    async with SessionLocal() as db, db.begin():
        row = (await db.scalars(select(SmsCode))).one()
        code, row.expires_at = links.code(row.id), datetime.now(UTC) - timedelta(seconds=1)
    assert (await asha.post("/api/v1/me/phone/verify", json={"code": code})).status_code == 422
    assert await texts.flush() == []  # an expired code isn't worth sending

    await askForCode(asha)
    async with SessionLocal() as db:
        code = links.code((await db.scalars(select(SmsCode).order_by(SmsCode.created_at.desc()))).first().id)
    await asha.patch("/api/v1/me/profile", json={"phone_e164": "+919812345679"})
    assert (await asha.post("/api/v1/me/phone/verify", json={"code": code})).status_code == 422

    # Changing the number doesn't buy more codes: 3 an hour for this traveller.
    assert (await askForCode(asha, "+919812345670")).status_code == 204
    assert (await askForCode(asha, "+919812345671")).status_code == 429


async def test_only_listed_countries_can_be_texted(asha):
    r = await askForCode(asha, "+14155552671")
    assert r.status_code == 422 and "country" in r.json()["detail"]


async def test_a_temporary_error_is_retried_and_a_refusal_is_not(asha, texts):
    await askForCode(asha)
    texts.fail = [twilio.Unavailable("503")]
    assert await texts.flush() == []
    waiting = await message()
    assert (
        waiting.status == "queued" and waiting.attempts == 1 and waiting.next_attempt_at > datetime.now(UTC)
    )
    await due()
    assert len(await texts.flush()) == 1

    async with SessionLocal() as db, db.begin():
        await db.execute(update(SmsMessage).values(status="queued"))
    await due()
    texts.fail = [twilio.Refused("21211")]
    assert await texts.flush() == []
    failed = await message()
    assert (failed.status, failed.error_code) == ("failed", "21211")


async def test_sending_gives_up_after_the_last_retry(asha, texts):
    await askForCode(asha)
    texts.fail = [twilio.Unavailable("503")] * 10
    for _ in range(8):
        await due()
        await sender.once(texts.send)
    assert (await message()).status == "failed" and len(texts.fail) == 4  # one try and five retries


async def test_a_text_left_half_sent_by_a_crash_goes_out_again(asha, texts):
    await askForCode(asha)
    assert len(await sender.claim()) == 1  # and then the process dies
    assert await texts.flush() == []
    await due()  # a minute later
    assert len(await texts.flush()) == 1


# --- delivery results ---


@pytest.fixture
def signing(monkeypatch):
    monkeypatch.setattr(settings, "twilio_auth_token", "secret")
    monkeypatch.setattr(settings, "public_api_base", "https://api.example.com")


async def report(messageId, status: str, *, token: str = "secret", **extra) -> int:
    path = f"/api/v1/webhooks/twilio/sms?id={messageId}"
    form = {"MessageSid": "SM1", "MessageStatus": status, **extra}
    signed = f"https://api.example.com{path}" + "".join(k + v for k, v in sorted(form.items()))
    digest = hmac.new(token.encode(), signed.encode(), hashlib.sha1).digest()
    headers = {"X-Twilio-Signature": base64.b64encode(digest).decode()}
    async with client() as c:
        return (await c.post(path, data=form, headers=headers)).status_code


async def test_delivery_results_only_move_forward(asha, texts, signing):
    await askForCode(asha)
    await texts.flush()
    sms = await message()
    assert await report(sms.id, "delivered") == 204
    assert (await message()).status == "delivered"
    assert await report(sms.id, "sent") == 204  # late
    assert (await message()).status == "delivered"
    assert await report(uuid.uuid4(), "delivered") == 204  # not ours: nothing to do


async def test_a_result_that_beats_our_own_bookkeeping_is_kept(asha, signing):
    await askForCode(asha)

    async def send(to, body, messageId):
        assert await report(messageId, "delivered") == 204
        return "SM1"

    await sender.once(send)
    assert (await message()).status == "delivered"


async def test_unsigned_results_are_refused(asha, texts, signing, monkeypatch):
    await askForCode(asha)
    await texts.flush()
    sms = await message()
    assert await report(sms.id, "failed", token="wrong") == 403
    monkeypatch.setattr(settings, "twilio_auth_token", "")
    assert await report(sms.id, "failed", token="") == 403  # not configured: nobody can sign
    assert (await message()).status == "sent"


# --- the real client ---


async def test_twilio_client(monkeypatch):
    seen: list[httpx.Request] = []
    reply = {"r": httpx.Response(201, json={"sid": "SM9"})}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return reply["r"]

    monkeypatch.setattr(twilio, "transport", httpx.MockTransport(handler))
    for name, value in {
        "twilio_account_sid": "AC1",
        "twilio_auth_token": "secret",
        "twilio_from_number": "+12025550100",
        "public_api_base": "https://api.example.com",
    }.items():
        monkeypatch.setattr(settings, name, value)

    with pytest.raises(twilio.Refused, match="not_allowlisted"):  # outside production, only listed numbers
        await twilio.send(MINE, "hi", uuid.uuid4())
    assert not seen
    monkeypatch.setattr(settings, "sms_allowlist", f"+911234567890, {MINE}")
    messageId = uuid.uuid4()
    assert await twilio.send(MINE, "hi", messageId) == "SM9"
    form = dict(httpx.QueryParams(seen[0].content.decode()))
    assert form["To"] == MINE and form["From"] == "+12025550100" and form["Body"] == "hi"
    assert form["StatusCallback"].endswith(f"?id={messageId}") and "/Accounts/AC1/" in str(seen[0].url)

    reply["r"] = httpx.Response(400, json={"code": 21211})
    with pytest.raises(twilio.Refused, match="21211"):
        await twilio.send(MINE, "hi", messageId)
    for status in (429, 500):
        reply["r"] = httpx.Response(status, text="busy")
        with pytest.raises(twilio.Unavailable):
            await twilio.send(MINE, "hi", messageId)


async def test_an_api_key_is_used_instead_of_the_auth_token(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"sid": "SM9"})

    monkeypatch.setattr(twilio, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(settings, "sms_allowlist", MINE)
    monkeypatch.setattr(settings, "twilio_account_sid", "AC1")
    monkeypatch.setattr(settings, "twilio_from_number", "+12025550100")
    monkeypatch.setattr(settings, "twilio_api_key", "SK1")
    monkeypatch.setattr(settings, "twilio_api_secret", "key-secret")
    assert await twilio.send(MINE, "hi", uuid.uuid4()) == "SM9"  # no auth token at all
    monkeypatch.setattr(settings, "twilio_auth_token", "token")
    await twilio.send(MINE, "hi", uuid.uuid4())
    monkeypatch.setattr(settings, "twilio_api_secret", "")  # half a key is no key
    await twilio.send(MINE, "hi", uuid.uuid4())
    used = [base64.b64decode(r.headers["Authorization"].removeprefix("Basic ")).decode() for r in seen]
    assert used == ["SK1:key-secret", "SK1:key-secret", "AC1:token"]
    assert all("/Accounts/AC1/" in str(r.url) for r in seen)


async def test_without_twilio_local_logs_the_text_and_production_refuses(monkeypatch, caplog):
    with caplog.at_level("INFO"):
        assert await twilio.send(MINE, "your code is 123456", uuid.uuid4()) == ""
    assert "your code is 123456" in caplog.text
    monkeypatch.setattr(settings, "app_env", "production")
    with pytest.raises(twilio.Refused, match="not_configured"):
        await twilio.send(MINE, "hi", uuid.uuid4())
