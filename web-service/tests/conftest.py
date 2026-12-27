"""Tests run against a real Postgres (nightshift_test), with the tables created from the models."""

import os
import re
from collections.abc import AsyncIterator
from pathlib import Path

from dotenv import dotenv_values  # comes with pydantic-settings

# Tests truncate every table, so they only ever use TEST_DATABASE_URL (env var, then the root .env).
# Set before any app import: app.core.config builds its settings at import time.
os.environ["DATABASE_URL"] = (
    os.environ.get("TEST_DATABASE_URL")
    or dotenv_values(Path(__file__).resolve().parents[2] / ".env").get("TEST_DATABASE_URL")
    or "postgresql://nightshift:nightshift@localhost:5432/nightshift_test"
)
os.environ["RUN_WORKER"] = "false"
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-bytes-long"
os.environ["INTERNAL_API_TOKENS"] = "test-token"
# The root .env may hold real keys: a test must never text anyone or look up a place.
for name in (
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_API_KEY",
    "TWILIO_API_SECRET",
    "TWILIO_FROM_NUMBER",
    "GEOCODING_API_KEY",
    "SMS_ALLOWLIST",
):
    os.environ[name] = ""
os.environ["CONSENT_REQUIRED"] = "false"
os.environ["LINK_SECRET"] = "test-link-secret"

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import func, text, update  # noqa: E402

from app import sender  # noqa: E402
from app.core.auth import CSRF_COOKIE, CSRF_HEADER  # noqa: E402
from app.core.db import SessionLocal, create_tables, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, User  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
async def tables() -> None:
    # Rebuilt each run: create_all never alters a table, so a stale test database would miss new columns.
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await create_tables()


@pytest.fixture(autouse=True)
async def clean_db() -> AsyncIterator[None]:
    yield
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def signed_up(email: str = "asha@example.com", timezone: str = "Asia/Kolkata") -> httpx.AsyncClient:
    """A client signed in as a new user, sending the CSRF header like the web app does."""
    c = client()
    r = await c.post(
        "/api/v1/auth/sign-up",
        json={
            "email": email,
            "password": "correct horse battery",
            "display_name": "Asha",
            "timezone": timezone,
        },
    )
    assert r.status_code == 201, r.text
    c.headers[CSRF_HEADER] = c.cookies[CSRF_COOKIE]
    return c


@pytest.fixture
async def asha() -> AsyncIterator[httpx.AsyncClient]:
    c = await signed_up()
    yield c
    await c.aclose()


@pytest.fixture
async def ravi() -> AsyncIterator[httpx.AsyncClient]:
    c = await signed_up("ravi@example.com")
    yield c
    await c.aclose()


@pytest.fixture
async def service() -> AsyncIterator[httpx.AsyncClient]:
    async with client() as c:
        c.headers["Authorization"] = "Bearer test-token"
        yield c


async def add_contact(
    c: httpx.AsyncClient,
    name: str = "Priya Sharma",
    relationship: str = "sister",
    phone: str = "+919876543210",
    aliases: list[str] | None = None,
) -> dict:
    r = await c.post(
        "/api/v1/contacts",
        json={"name": name, "phone_e164": phone, "relationship": relationship, "aliases": aliases or []},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def start_journey(c: httpx.AsyncClient, contact_id: str, **fields) -> dict:
    """Office → Home, 60 min, 3 calls every 15 min, 2 retries; confirmed now. Returns the detail."""
    body = {
        "origin_label": "Office",
        "destination_label": "Home",
        "expected_duration_min": 60,
        "checkin_interval_min": 15,
        "checkin_count": 3,
        "retry_attempts": 2,
        "escalation_contact_id": contact_id,
        **fields,
    }
    draft = (await c.post("/api/v1/journeys/drafts", json=body)).json()
    r = await c.post(f"/api/v1/journeys/{draft['journey']['id']}/confirm")
    assert r.status_code == 200, r.text
    return r.json()


async def verify_phone(c: httpx.AsyncClient, phone: str = "+919812345678") -> None:
    """Straight into the database: test_sms.py covers the real way."""
    await c.patch("/api/v1/me/profile", json={"phone_e164": phone})
    async with SessionLocal() as db, db.begin():
        await db.execute(update(User).where(User.phone_e164 == phone).values(phone_verified_at=func.now()))


def link_token(body: str) -> str:
    return re.search(r"#([\w-]{43})", body)[1]


ALL = {"calls": True, "journey": True, "location": True}


async def accepted_contact(c: httpx.AsyncClient, texts: "Texts", permissions: dict = ALL, **contact) -> dict:
    """A contact who went through the whole invitation. Returns them, with their link in `token`."""
    await verify_phone(c)
    saved = await add_contact(c, **contact)
    assert (await c.post(f"/api/v1/contacts/{saved['id']}/invite")).status_code == 200
    token = link_token((await texts.flush())[-1][1])
    async with client() as them:
        assert (await them.post("/api/v1/invites/code", json={"token": token})).status_code == 204
        code = (await texts.flush())[-1][1][:6]
        r = await them.post(
            "/api/v1/invites/accept", json={"token": token, "code": code, "permissions": permissions}
        )
    assert r.status_code == 200, r.text
    await texts.flush()  # the welcome
    saved = next(x for x in (await c.get("/api/v1/contacts")).json() if x["id"] == saved["id"])
    return {**saved, "token": token}


class Texts(list):
    """What the fake Twilio was asked to send, as (to, body). `fail` is raised instead, once per item."""

    def __init__(self) -> None:
        self.fail: list[Exception] = []

    async def send(self, to: str, body: str, messageId) -> str:
        if self.fail:
            raise self.fail.pop(0)
        self.append((to, body))
        return f"SM{len(self)}"

    async def flush(self) -> list[tuple[str, str]]:
        """Send everything that is due, and return just what went out this time."""
        before = len(self)
        while await sender.once(self.send):
            pass
        return self[before:]


@pytest.fixture
def texts() -> Texts:
    return Texts()
