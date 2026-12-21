"""M1 sign-in and profile, M2 emergency contacts."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.core.auth import ACCESS_COOKIE, CSRF_HEADER, RateLimit
from app.core.db import SessionLocal
from app.core.errors import TooManyRequests
from app.models import AuthSession
from tests.conftest import add_contact, client, start_journey

PASSWORD = "correct horse battery"


async def test_sign_up_out_in_and_me(asha):
    me = (await asha.get("/api/v1/auth/me")).json()
    assert me["email"] == "asha@example.com" and me["timezone"] == "Asia/Kolkata"

    assert (await asha.post("/api/v1/auth/sign-out")).status_code == 204
    assert (await asha.get("/api/v1/auth/me")).status_code == 401

    r = await asha.post("/api/v1/auth/sign-in", json={"email": "ASHA@example.com", "password": PASSWORD})
    assert r.status_code == 200
    assert (await asha.get("/api/v1/auth/me")).json()["id"] == me["id"]


async def test_duplicate_email_and_wrong_password(asha):
    async with client() as c:
        r = await c.post(
            "/api/v1/auth/sign-up",
            json={"email": "asha@example.com", "password": PASSWORD, "display_name": "Other"},
        )
        assert r.status_code == 409
        r = await c.post(
            "/api/v1/auth/sign-in", json={"email": "asha@example.com", "password": "wrong-password"}
        )
        assert r.status_code == 401 and r.headers["content-type"] == "application/problem+json"
        r = await c.post("/api/v1/auth/sign-in", json={"email": "nobody@example.com", "password": PASSWORD})
        assert r.status_code == 401


async def test_refresh_rotates_and_old_token_stops_working(asha):
    old_refresh = asha.cookies["ns_refresh"]
    asha.cookies.delete(ACCESS_COOKIE)
    assert (await asha.get("/api/v1/auth/me")).status_code == 401
    r = await asha.post("/api/v1/auth/refresh")
    assert r.status_code == 200 and asha.cookies["ns_refresh"] != old_refresh
    assert (await asha.get("/api/v1/auth/me")).status_code == 200

    async with client() as stale:
        stale.cookies.set("ns_refresh", old_refresh, path="/api/v1/auth")
        stale.cookies.set("ns_csrf", "x")
        stale.headers[CSRF_HEADER] = "x"
        assert (await stale.post("/api/v1/auth/refresh")).status_code == 401


async def test_csrf_required_on_cookie_authenticated_writes(asha):
    del asha.headers[CSRF_HEADER]
    r = await asha.patch("/api/v1/me/profile", json={"display_name": "A"})
    assert r.status_code == 403
    assert (await asha.get("/api/v1/me/profile")).status_code == 200  # reads don't need it


async def test_sign_in_rate_limited():
    async with client() as c:
        codes = [
            (
                await c.post("/api/v1/auth/sign-in", json={"email": "x@example.com", "password": "nope"})
            ).status_code
            for _ in range(11)
        ]
    assert codes[:10] == [401] * 10 and codes[10] == 429


async def test_profile_phone_validation(asha):
    r = await asha.patch("/api/v1/me/profile", json={"phone_e164": "12345"})
    assert r.status_code == 422 and "country code" in r.json()["detail"]
    r = await asha.patch(
        "/api/v1/me/profile",
        json={
            "phone_e164": "+91 98765 43210",
            "preferred_language": "hi",
            "notification_channels": ["sms", "voice_call"],
            "escalation_preference": "sms_only",
            "location_sharing_default": "off",
        },
    )
    assert r.status_code == 200
    assert r.json()["phone_e164"] == "+919876543210" and r.json()["escalation_preference"] == "sms_only"
    assert (await asha.patch("/api/v1/me/profile", json={"timezone": "Mars/Base"})).status_code == 422
    # Only languages the voice stack speaks; anything else would quietly get an English voice.
    for unsupported in ("fr", "ta-IN", "en-US"):
        r = await asha.patch("/api/v1/me/profile", json={"preferred_language": unsupported})
        assert r.status_code == 422, unsupported


async def test_defaults_round_trip(asha):
    priya = await add_contact(asha)
    body = {
        "checkin_interval_min": 10,
        "checkin_count": 4,
        "retry_attempts": 1,
        "retry_gap_min": 2,
        "default_contact_id": priya["id"],
        "share_location": False,
    }
    assert (await asha.put("/api/v1/me/journey-defaults", json=body)).json() == body


async def test_contacts_crud_and_isolation(asha, ravi):
    priya = await add_contact(asha, aliases=["didi"])
    other = await add_contact(asha, "Arjun", "friend", "+919812345678")
    assert priya["consent_status"] is None

    r = await asha.patch(
        f"/api/v1/contacts/{priya['id']}", json={"name": "Priya S", "phone_e164": "+91 98765 43211"}
    )
    assert r.json()["name"] == "Priya S" and r.json()["phone_e164"] == "+919876543211"
    assert (
        await asha.post("/api/v1/contacts", json={"name": "Dup", "phone_e164": "+919812345678"})
    ).status_code == 409

    assert (await asha.delete(f"/api/v1/contacts/{other['id']}")).status_code == 204
    assert [c["name"] for c in (await asha.get("/api/v1/contacts")).json()] == ["Priya S"]

    # Another user can't see, edit or delete Asha's contacts.
    assert (await ravi.get("/api/v1/contacts")).json() == []
    assert (await ravi.patch(f"/api/v1/contacts/{priya['id']}", json={"name": "x"})).status_code == 404
    assert (await ravi.delete(f"/api/v1/contacts/{priya['id']}")).status_code == 404


async def test_contact_in_use_needs_reassignment(asha):
    priya = await add_contact(asha)
    arjun = await add_contact(asha, "Arjun", "friend", "+919812345678")
    detail = await start_journey(asha, priya["id"])
    jid = detail["journey"]["id"]

    r = await asha.delete(f"/api/v1/contacts/{priya['id']}")
    assert r.status_code == 409 and r.json()["journey_ids"] == [jid]

    assert (await asha.delete(f"/api/v1/contacts/{priya['id']}?reassign_to={arjun['id']}")).status_code == 204
    detail = (await asha.get(f"/api/v1/journeys/{jid}")).json()
    assert detail["journey"]["escalation_contact_id"] == arjun["id"]
    assert detail["events"][-1]["kind"] == "escalation_contact_changed"


async def test_reusing_a_rotated_refresh_token_ends_the_session(asha):
    stolen = asha.cookies["ns_refresh"]
    assert (
        await asha.post("/api/v1/auth/refresh")
    ).status_code == 200  # the owner rotates; the thief kept a copy
    async with SessionLocal() as db, db.begin():  # rotated more than the grace period ago
        await db.execute(update(AuthSession).values(updated_at=datetime.now(UTC) - timedelta(minutes=5)))
    async with client() as thief:
        thief.cookies.set("ns_refresh", stolen, path="/api/v1/auth")
        thief.cookies.set("ns_csrf", "x")
        thief.headers[CSRF_HEADER] = "x"
        assert (await thief.post("/api/v1/auth/refresh")).status_code == 401
    async with SessionLocal() as db:  # the whole session is revoked, so the owner's newer token is dead too
        assert await db.scalar(select(AuthSession.revoked_at)) is not None


async def test_rate_limit_is_shared_between_instances():
    a, b = RateLimit(limit=3, window_sec=60), RateLimit(limit=3, window_sec=60)  # two app instances
    await a.check("k")
    await b.check("k")
    await a.check("k")
    with pytest.raises(TooManyRequests):
        await b.check("k")
    await b.check("another key")  # keys are independent
