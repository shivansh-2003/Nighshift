"""Invitations: asking, answering, withdrawing, and who can't be alerted."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app import worker
from app.core import links
from app.core.config import settings
from app.core.db import SessionLocal
from app.models import ContactInvitation, OutboxEvent, SmsCode, SmsMessage
from tests.conftest import (
    ALL,
    accepted_contact,
    add_contact,
    client,
    link_token,
    start_journey,
    verify_phone,
)

C, INV = "/api/v1/contacts", "/api/v1/invites"


@pytest.fixture
async def priya():
    """The contact's own browser: no account and no cookies."""
    async with client() as c:
        yield c


@pytest.fixture
def strict(monkeypatch):
    monkeypatch.setattr(settings, "consent_required", True)


async def status(asha) -> str | None:
    return (await asha.get(C)).json()[0]["consent_status"]


async def invited(asha, texts, **contact) -> tuple[str, str]:
    """(contact id, link token)"""
    await verify_phone(asha)
    cid = (await add_contact(asha, **contact))["id"]
    r = await asha.post(f"{C}/{cid}/invite")
    assert r.status_code == 200 and r.json()["consent_status"] == "pending", r.text
    return cid, link_token((await texts.flush())[-1][1])


async def test_inviting_needs_the_travellers_verified_phone(asha, texts):
    cid = (await add_contact(asha))["id"]
    r = await asha.post(f"{C}/{cid}/invite")
    assert r.status_code == 409 and "your own phone" in r.json()["detail"]
    assert await texts.flush() == [] and await status(asha) is None


async def test_accepting_takes_the_link_and_the_code(asha, priya, texts):
    cid, token = await invited(asha, texts)
    seen = (await priya.post(f"{INV}/view", json={"token": token})).json()
    assert seen["state"] == "open" and seen["traveller_name"] == "Asha"
    assert seen["traveller_phone_last4"] == "5678" and "+91" not in str(seen)
    assert await status(asha) == "pending"  # looking is never a yes

    # Someone with a forwarded link doesn't get the code.
    body = {"token": token, "code": "000000", "permissions": ALL}
    assert (await priya.post(f"{INV}/accept", json=body)).status_code == 422
    assert (await priya.post(f"{INV}/code", json={"token": token})).status_code == 204
    [(to, words)] = await texts.flush()
    assert to == "+919876543210"
    wrong = "000000" if words[:6] != "000000" else "111111"
    assert (await priya.post(f"{INV}/accept", json={**body, "code": wrong})).status_code == 422
    assert await status(asha) == "pending"

    body["code"] = words[:6]
    assert (await priya.post(f"{INV}/accept", json=body)).json()["state"] == "accepted"
    [(to, welcome)] = await texts.flush()
    assert to == "+919876543210" and "emergency contact for Asha" in welcome and link_token(welcome) == token
    # Twice is the same success, without a second welcome, and can't change what was agreed.
    again = await priya.post(f"{INV}/accept", json={**body, "permissions": {**ALL, "calls": False}})
    assert again.json()["state"] == "accepted" and await texts.flush() == []
    contact = (await asha.get(C)).json()[0]
    assert contact["consent_status"] == "accepted" and contact["contact_permissions"] == ALL
    kinds = [m["kind"] for m in (await asha.get(f"{C}/{cid}/messages")).json()]
    assert kinds == ["welcome", "contact_code", "invitation"]


async def test_declining_and_the_limit_on_asking_again(asha, priya, texts):
    cid, token = await invited(asha, texts)
    for _ in range(2):  # a double tap
        assert (await priya.post(f"{INV}/decline", json={"token": token})).json()["state"] == "declined"
    assert await status(asha) == "declined"
    assert (await priya.post(f"{INV}/code", json={"token": token})).status_code == 409

    assert (await asha.post(f"{C}/{cid}/invite")).status_code == 200  # once more is allowed
    second = link_token((await texts.flush())[-1][1])
    # The old link still says what was answered, and can't be used to accept.
    assert (await priya.post(f"{INV}/view", json={"token": token})).json()["state"] == "declined"
    assert (await priya.post(f"{INV}/code", json={"token": token})).status_code == 409
    await priya.post(f"{INV}/decline", json={"token": second})
    assert (await asha.post(f"{C}/{cid}/invite")).status_code == 409

    # Removing and adding them again doesn't reset it.
    await asha.delete(f"{C}/{cid}")
    again = (await add_contact(asha))["id"]
    assert (await asha.post(f"{C}/{again}/invite")).status_code == 409
    assert await texts.flush() == []


async def test_a_stranger_is_never_asked_again_by_this_traveller(asha, ravi, priya, texts):
    cid, token = await invited(asha, texts)
    r = await priya.post(f"{INV}/decline", json={"token": token, "unknown_person": True})
    assert r.json()["state"] == "declined"
    r = await asha.post(f"{C}/{cid}/invite")
    assert r.status_code == 409 and "don't know you" in r.json()["detail"]
    await verify_phone(ravi, "+919812345670")
    theirs = (await add_contact(ravi))["id"]
    assert (await ravi.post(f"{C}/{theirs}/invite")).status_code == 200  # someone else still may


async def test_one_reminder_per_invitation(asha, texts):
    cid, token = await invited(asha, texts)
    assert (await asha.post(f"{C}/{cid}/invite")).status_code == 409  # already waiting
    r = await asha.post(f"{C}/{cid}/remind")
    assert r.status_code == 200 and r.json()["invitation"]["reminded_at"]
    [(_, body)] = await texts.flush()
    assert link_token(body) == token
    assert (await asha.post(f"{C}/{cid}/remind")).status_code == 409
    assert (await asha.get(C)).json()[0]["invitation"]["expires_at"]


async def test_invitations_run_out_after_a_week(asha, priya, texts):
    cid, token = await invited(asha, texts)
    async with SessionLocal() as db, db.begin():
        await db.execute(
            update(ContactInvitation).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert (
        await priya.post(f"{INV}/code", json={"token": token})
    ).status_code == 409  # before the worker looks
    assert (await priya.post(f"{INV}/view", json={"token": token})).json()["state"] == "expired"
    await worker.tick()
    assert await status(asha) == "expired"
    assert (await asha.post(f"{C}/{cid}/remind")).status_code == 409
    assert (await asha.post(f"{C}/{cid}/invite")).status_code == 200


async def test_daily_limits_on_invitations(asha, ravi, texts):
    await verify_phone(asha)
    for n in range(6):
        cid = (await add_contact(asha, phone=f"+91987654321{n}"))["id"]
        r = await asha.post(f"{C}/{cid}/invite")
        assert r.status_code == (200 if n < 5 else 429), r.text

    async with SessionLocal() as db, db.begin():  # two other travellers already asked this number today
        row = (await db.scalars(select(ContactInvitation).limit(1))).one()
        for _ in range(3):
            db.add(
                ContactInvitation(
                    contact_id=row.contact_id,
                    user_id=row.user_id,
                    phone_e164="+919876500000",
                    terms_version=1,
                    expires_at=row.expires_at,
                )
            )
    await verify_phone(ravi, "+919812345670")
    cid = (await add_contact(ravi, phone="+919876500000"))["id"]
    assert (await ravi.post(f"{C}/{cid}/invite")).status_code == 429


async def test_a_new_number_suspends_the_contact_and_kills_the_link(asha, priya, texts):
    contact = await accepted_contact(asha, texts)
    path = f"{C}/{contact['id']}"
    assert (await asha.patch(path, json={"name": "Priya S"})).json()["consent_status"] == "accepted"
    assert (await asha.patch(path, json={"phone_e164": "+919876543211"})).json()[
        "consent_status"
    ] == "suspended"
    assert (await priya.post(f"{INV}/view", json={"token": contact["token"]})).status_code == 404
    await asha.patch(path, json={"phone_e164": "+919876543210"})  # changing it back isn't consent either
    assert await status(asha) == "suspended"
    assert (await priya.post(f"{INV}/view", json={"token": contact["token"]})).status_code == 404


async def test_withdrawing_during_a_journey_warns_the_traveller(asha, priya, service, texts):
    contact = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, contact["id"]))["journey"]["id"]
    async with SessionLocal() as db:
        before = len((await db.scalars(select(OutboxEvent))).all())
    for _ in range(2):
        r = await priya.post(f"{INV}/withdraw", json={"token": contact["token"]})
        assert r.status_code == 200 and r.json()["state"] == "ended"
    [(to, body)] = await texts.flush()  # one text, to the traveller
    assert to == "+919812345678" and "Priya can no longer be alerted" in body
    detail = (await asha.get(f"/api/v1/journeys/{jid}")).json()
    assert detail["journey"]["status"] == "active"  # check-in calls go on
    assert "contact_consent_changed" in [e["kind"] for e in detail["events"]]
    async with SessionLocal() as db:
        assert len((await db.scalars(select(OutboxEvent))).all()) == before + 1  # the voice service re-reads
    ctx = (await service.get(f"/internal/v1/journeys/{jid}/call-context")).json()
    assert ctx["escalation_contact"]["consent_status"] == "revoked"


async def test_withdrawing_without_a_journey_texts_nobody(asha, priya, texts):
    contact = await accepted_contact(asha, texts)
    await priya.post(f"{INV}/withdraw", json={"token": contact["token"]})
    assert await status(asha) == "revoked" and await texts.flush() == []


async def test_removing_a_contact_is_silent_and_ends_their_link(asha, priya, texts):
    contact = await accepted_contact(asha, texts)
    await asha.delete(f"{C}/{contact['id']}")
    assert await texts.flush() == []
    assert (await priya.post(f"{INV}/view", json={"token": contact["token"]})).status_code == 404


async def test_an_invitation_cancelled_before_it_was_sent_stays_unsent(asha, texts):
    await verify_phone(asha)
    cid = (await add_contact(asha))["id"]
    await asha.post(f"{C}/{cid}/invite")
    await asha.delete(f"{C}/{cid}")
    assert await texts.flush() == []
    async with SessionLocal() as db:
        assert (await db.scalars(select(SmsMessage))).one().status == "cancelled"


async def test_links_are_checked(priya):
    assert (await priya.post(f"{INV}/view", json={"token": "x" * 43})).status_code == 404


async def test_a_name_cant_smuggle_a_link_into_a_text(asha, texts):
    await asha.patch("/api/v1/me/profile", json={"display_name": "Bank https://evil.example/login प्रिया"})
    await invited(asha, texts)
    async with SessionLocal() as db, db.begin():
        await db.execute(update(SmsMessage).values(status="queued", next_attempt_at=datetime.now(UTC)))
    [(_, body)] = await texts.flush()
    assert "evil.example" not in body and "://evil" not in body and "प्रिया" in body


async def test_someone_elses_contact_cant_be_invited(asha, ravi):
    cid = (await add_contact(asha))["id"]
    for action in ("invite", "remind"):
        assert (await ravi.post(f"{C}/{cid}/{action}")).status_code == 404
    assert (await ravi.get(f"{C}/{cid}/messages")).status_code == 404


# --- the gate ---


async def test_only_accepted_contacts_can_be_chosen(strict, asha, priya, service, texts):
    never = await add_contact(asha, "Meena", "mother", "+919811111111")

    async def choose(cid: str) -> tuple[int, str]:
        r = await asha.post("/api/v1/journeys/drafts", json={"escalation_contact_id": cid})
        return r.status_code, r.json().get("detail", "")

    code, why = await choose(never["id"])
    assert code == 422 and "invit" in why
    cid, token = await invited(asha, texts)
    code, why = await choose(cid)
    assert code == 422 and "hasn't accepted yet" in why and "reminder" in why
    await priya.post(f"{INV}/decline", json={"token": token})
    assert (await choose(cid))[0] == 422

    ok = await accepted_contact(asha, texts, name="Ravi", phone="+919822222222")
    jid = (await start_journey(asha, ok["id"]))["journey"]["id"]
    # Changing to someone who hasn't agreed is refused too.
    change = {"changes": [{"type": "set_escalation_contact", "params": {"contact_id": never["id"]}}]}
    assert (await asha.post(f"/api/v1/journeys/{jid}/changes", json=change)).status_code == 422
    r = await asha.delete(f"{C}/{ok['id']}", params={"reassign_to": never["id"]})
    assert r.status_code == 422


async def test_a_default_contact_who_hasnt_accepted_cant_start_a_journey(strict, asha):
    meena = await add_contact(asha)
    defaults = (await asha.get("/api/v1/me/journey-defaults")).json()
    await asha.put("/api/v1/me/journey-defaults", json={**defaults, "default_contact_id": meena["id"]})
    body = {"origin_label": "Office", "destination_label": "Home", "expected_duration_min": 60}
    draft = (await asha.post("/api/v1/journeys/drafts", json=body)).json()["journey"]["id"]
    assert (await asha.post(f"/api/v1/journeys/{draft}/confirm")).status_code == 422


async def test_the_voice_service_is_told_a_contact_was_never_invited(asha, service, monkeypatch):
    meena = await add_contact(asha)
    jid = (await start_journey(asha, meena["id"]))["journey"]["id"]
    path = f"/internal/v1/journeys/{jid}/call-context"
    assert (await service.get(path)).json()["escalation_contact"]["consent_status"] is None
    monkeypatch.setattr(settings, "consent_required", True)  # it treats null as usable, so say otherwise
    assert (await service.get(path)).json()["escalation_contact"]["consent_status"] == "not_invited"


async def test_code_requests_are_limited_per_number(asha, priya, texts):
    _, token = await invited(asha, texts)
    codes = [(await priya.post(f"{INV}/code", json={"token": token})).status_code for _ in range(4)]
    assert codes == [204, 204, 204, 429]
    async with SessionLocal() as db:
        rows = (await db.scalars(select(SmsCode).order_by(SmsCode.created_at))).all()
    # Only the newest one works.
    body = {"token": token, "permissions": ALL}
    r = await priya.post(f"{INV}/accept", json={**body, "code": links.code(rows[0].id)})
    assert r.status_code == 422
    r = await priya.post(f"{INV}/accept", json={**body, "code": links.code(rows[-1].id)})
    assert r.status_code == 200


async def test_the_app_is_told_who_can_be_alerted(asha, texts, monkeypatch):
    priya = await accepted_contact(asha, texts)
    meena = await add_contact(asha, "Meena", "mother", "+919811111111")

    async def eligible() -> dict[str, bool]:
        return {c["name"].split()[0]: c["eligible"] for c in (await asha.get("/api/v1/contacts")).json()}

    assert meena["eligible"] is True and await eligible() == {"Priya": True, "Meena": True}
    monkeypatch.setattr(settings, "consent_required", True)
    assert await eligible() == {"Priya": True, "Meena": False}
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    async with client() as them:
        await them.post("/api/v1/invites/withdraw", json={"token": priya["token"]})
    detail = (await asha.get(f"/api/v1/journeys/{jid}")).json()
    assert detail["escalation_contact"]["eligible"] is False
