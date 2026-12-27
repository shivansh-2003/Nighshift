"""What a contact is told when something is wrong, and when it is over. And where the traveller was."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, update

from app.core import twilio
from app.core.config import settings
from app.core.db import SessionLocal
from app.domain import location, retention
from app.models import Alert, CheckIn, Journey, SmsMessage
from tests.conftest import ALL, accepted_contact, add_contact, client, link_token, start_journey

J, API = "/api/v1/journeys", "/internal/v1"
PRIYA, ASHA = "+919876543210", "+919812345678"


async def kinds(asha, jid: str) -> list[str]:
    return [e["kind"] for e in (await asha.get(f"{J}/{jid}")).json()["events"]]


async def missed(service, jid: str) -> httpx.Response:
    """The first check-in rang out, retries and all, and the voice service gives up."""
    async with SessionLocal() as db, db.begin():
        at = datetime.now(UTC) - timedelta(minutes=6)
        first = (CheckIn.journey_id == jid) & (CheckIn.seq == 1)
        await db.execute(
            update(CheckIn).where(first).values(status="no_answer", due_at=at, outcome_at=func.now())
        )
    return await service.post(f"{API}/journeys/{jid}/escalate", json={"reason": "missed_checkins"})


async def context(service, jid: str) -> dict:
    return (await service.get(f"{API}/journeys/{jid}/call-context")).json()


async def test_missed_checkins_text_the_contact_once(asha, service, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    assert (await missed(service, jid)).status_code == 200
    assert (await context(service, jid))["alert"] == {"sms_status": "queued", "sms_sent_at": None}
    await service.post(f"{API}/journeys/{jid}/escalate", json={"reason": "missed_checkins"})  # a retry
    [(to, body)] = await texts.flush()
    assert to == PRIYA and body.startswith("NightShift alert about Asha. Asha hasn't answered our check-in")
    for said in (
        "This doesn't prove Asha is in danger",
        "from Office to Home",
        "We have not contacted the police",
        "Not confirmed safe on this journey yet",
        "/alert#",
        "Location isn't shared for this journey",
    ):
        assert said in body
    alert = (await context(service, jid))["alert"]
    assert alert["sms_status"] == "sent" and alert["sms_sent_at"]
    assert "contact_sms_sent" in await kinds(asha, jid)


async def test_calls_that_were_answered_are_not_called_unanswered(asha, service, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await missed(service, jid)
    async with SessionLocal() as db, db.begin():
        await db.execute(update(CheckIn).where(CheckIn.seq == 1).values(status="uncertain"))
    [(_, body)] = await texts.flush()
    assert "hasn't answered" not in body and "hasn't confirmed being safe" in body


async def test_two_sos_presses_at_once_send_one_text(asha, service, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    pressed = await asyncio.gather(*(asha.post(f"{J}/{jid}/sos", json={}) for _ in range(4)))
    assert {r.status_code for r in pressed} == {200}
    assert "alerting Priya" in pressed[0].json()["message"] and "112" in pressed[0].json()["message"]
    # The voice service then escalates for the same SOS: still one text.
    assert (await service.post(f"{API}/journeys/{jid}/escalate", json={"reason": "sos"})).status_code == 200
    [(to, body)] = await texts.flush()
    assert to == PRIYA and body.startswith("URGENT NightShift alert. Asha asked for help at")
    assert "call 112" in body and "on the way" not in body


async def test_an_sos_after_missed_checkins_is_news(asha, service, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await missed(service, jid)
    await asha.post(f"{J}/{jid}/sos", json={})
    assert [b.split(".")[0] for _, b in await texts.flush()] == [
        "NightShift alert about Asha",
        "URGENT NightShift alert",
    ]
    async with SessionLocal() as db, db.begin():  # and pressing again much later is news too
        await db.execute(update(Alert).values(opened_at=datetime.now(UTC) - timedelta(minutes=11)))
    await asha.post(f"{J}/{jid}/sos", json={})
    assert len(await texts.flush()) == 1


async def test_someone_who_didnt_agree_gets_nothing(asha, service, texts, monkeypatch):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    async with client() as them:
        await them.post("/api/v1/invites/withdraw", json={"token": priya["token"]})
    await texts.flush()  # the traveller is told
    r = await asha.post(f"{J}/{jid}/sos", json={})
    assert "alerting" not in r.json()["message"] and "112" in r.json()["message"]
    await missed(service, jid)
    assert await texts.flush() == [] and "escalation_skipped" in await kinds(asha, jid)
    assert (await context(service, jid))["alert"] is None


async def test_withdrawing_stops_a_text_that_is_still_waiting(asha, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await asha.post(f"{J}/{jid}/sos", json={})
    async with client() as them:
        await them.post("/api/v1/invites/withdraw", json={"token": priya["token"]})
    assert [to for to, _ in await texts.flush()] == [ASHA]


async def test_until_consent_is_required_a_contact_never_asked_is_still_alerted(asha, texts):
    meena = await add_contact(asha)
    jid = (await start_journey(asha, meena["id"]))["journey"]["id"]
    await asha.post(f"{J}/{jid}/sos", json={})
    [(_, body)] = await texts.flush()
    assert "from Office to Home" in body


@pytest.mark.parametrize(
    ("ending", "says"), [("complete", "told us at"), ("cancel", "Asha ended the journey at")]
)
async def test_one_closing_text_when_it_is_over(asha, service, texts, ending, says):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await missed(service, jid)
    await asha.post(f"{J}/{jid}/sos", json={})  # two alerts, one contact
    assert len(await texts.flush()) == 2
    await asha.post(f"{J}/{jid}/{ending}", json={})
    [(to, body)] = await texts.flush()
    assert to == PRIYA and body.startswith("Update from NightShift") and says in body
    assert "You may still want to call Asha" in body and "Location sharing" not in body


async def test_a_journey_without_an_alert_ends_quietly(asha, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await asha.post(f"{J}/{jid}/complete", json={})
    assert await texts.flush() == []


async def test_an_alert_that_never_went_out_needs_no_closing(asha, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await asha.post(f"{J}/{jid}/sos", json={})
    await asha.post(f"{J}/{jid}/complete", json={})  # pressed by mistake, and closed at once
    assert await texts.flush() == []


async def test_a_failed_alert_shows_on_the_timeline(asha, service, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await asha.post(f"{J}/{jid}/sos", json={})
    texts.fail = [twilio.Refused("30003")]
    assert await texts.flush() == []
    log = await kinds(asha, jid)
    assert "contact_sms_failed" in log and "contact_sms_sent" not in log
    assert (await context(service, jid))["alert"] == {"sms_status": "failed", "sms_sent_at": None}


async def test_pressing_sos_again_after_a_failed_text_tries_again(asha, texts):
    priya = await accepted_contact(asha, texts)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await asha.post(f"{J}/{jid}/sos", json={})
    texts.fail = [twilio.Refused("30003")]
    assert await texts.flush() == []
    await asha.post(f"{J}/{jid}/sos", json={})
    assert [to for to, _ in await texts.flush()] == [PRIYA]


async def test_the_voice_service_learns_the_preference_and_permissions(asha, service, texts):
    priya = await accepted_contact(asha, texts, {**ALL, "calls": False})
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    ctx = await context(service, jid)
    assert ctx["escalation_preference"] == "sms_then_call"
    assert ctx["escalation_contact"]["permissions"] == {"calls": False}
    await asha.patch("/api/v1/me/profile", json={"escalation_preference": "sms_only"})
    assert (await context(service, jid))["escalation_preference"] == "sms_only"


async def test_without_the_journey_permission_the_route_is_hidden_everywhere(asha, service, texts):
    priya = await accepted_contact(asha, texts, {**ALL, "journey": False})
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await missed(service, jid)
    ctx = await context(service, jid)
    assert ctx["origin_label"] is ctx["destination_label"] is ctx["expected_arrival_at"] is None
    assert "Office" not in str(ctx)  # nor in the event log
    [(_, body)] = await texts.flush()
    assert "Office" not in body and "Home" not in body and "confirmed safe" not in body
    async with client() as them:
        page = await them.post("/api/v1/alerts/view", json={"token": link_token(body)})
    assert page.json()["destination"] is None and page.json()["last_confirmed_at"] is None


# --- location ---


def position(minutesAgo: float = 0, **fields) -> dict:
    at = datetime.now(UTC) - timedelta(minutes=minutesAgo)
    return {"lat": 12.9756, "lng": 77.6067, "accuracy_m": 20, "captured_at": at.isoformat(), **fields}


async def sharing_journey(asha, texts, permissions: dict = ALL) -> tuple[dict, str]:
    priya = await accepted_contact(asha, texts, permissions)
    offered = {"calls": True, "journey": True, "location": True}
    await asha.patch(f"/api/v1/contacts/{priya['id']}", json={"traveller_permissions": offered})
    return priya, (await start_journey(asha, priya["id"], share_location=True))["journey"]["id"]


@pytest.fixture
def places(monkeypatch):
    """A fake Google. `asked` holds each lookup."""
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        parts = [
            {"long_name": "Ashok Nagar", "types": ["political", "sublocality"]},
            {"long_name": "MG Road", "types": ["route"]},
        ]
        return httpx.Response(200, json={"status": "OK", "results": [{"address_components": parts}]})

    monkeypatch.setattr(settings, "geocoding_api_key", "k")
    monkeypatch.setattr(location, "transport", httpx.MockTransport(handler))
    return asked


async def test_sharing_is_off_until_chosen(asha):
    assert (await asha.get("/api/v1/me/journey-defaults")).json()["share_location"] is False
    assert (await asha.get("/api/v1/auth/me")).json()["location_sharing_default"] == "off"
    contact = await add_contact(asha)
    assert contact["traveller_permissions"]["location"] is False


async def test_only_the_newest_position_is_kept_and_the_version_stays(asha, texts):
    _, jid = await sharing_journey(asha, texts)
    version = (await asha.get(f"{J}/{jid}")).json()["journey"]["version"]
    path = f"{J}/{jid}/location"
    assert (await asha.put(path, json=position(1, lat=12.5))).json() == {"saved": True}
    assert (await asha.put(path, json=position(5, lat=11.0))).json() == {
        "saved": False
    }  # older, out of order
    journey = (await asha.get(f"{J}/{jid}")).json()["journey"]
    assert journey["last_location"]["lat"] == 12.5 and journey["version"] == version

    # A phone whose clock is ahead can't look fresher than now, or block the next update.
    assert (await asha.put(path, json=position(-90))).json() == {"saved": True}
    at = (await asha.get(f"{J}/{jid}")).json()["journey"]["last_location"]["recorded_at"]
    assert datetime.fromisoformat(at) <= datetime.now(UTC)
    assert (await asha.put(path, json=position(0, lat=123))).status_code == 422


async def test_turning_it_off_erases_the_position_and_ignores_late_updates(asha, ravi, texts):
    _, jid = await sharing_journey(asha, texts)
    path = f"{J}/{jid}/location"
    await asha.put(path, json=position())
    assert (await ravi.put(path, json=position())).status_code == 404
    assert (await ravi.delete(path)).status_code == 404
    assert (await asha.delete(path)).status_code == 204
    assert (await asha.put(path, json=position())).json() == {"saved": False}
    journey = (await asha.get(f"{J}/{jid}")).json()["journey"]
    assert journey["last_location"] is None and journey["share_location"] is False
    assert journey["status"] == "active"


async def test_an_alert_names_the_place_once_per_position(asha, service, texts, places):
    _, jid = await sharing_journey(asha, texts)
    await asha.put(f"{J}/{jid}/location", json=position(2))
    ctx = await context(service, jid)
    assert ctx["last_location"] is None and not places  # no alert: nobody sees it and nobody looks it up
    await asha.post(f"{J}/{jid}/sos", json={})
    [(_, body)] = await texts.flush()
    assert "Last known location: near MG Road at " in body and "Map: " in body
    ctx = await context(service, jid)
    assert ctx["share_location"] is True and ctx["last_location"]["label"] == "MG Road"
    assert ctx["last_location"]["recorded_at"] and "lat" not in ctx["last_location"]
    assert len(places) == 1


async def test_the_page_shows_the_position_and_stops_when_it_is_over(asha, texts, places):
    _, jid = await sharing_journey(asha, texts)
    await asha.put(f"{J}/{jid}/location", json=position(2))
    await asha.post(f"{J}/{jid}/sos", json={})
    token = link_token((await texts.flush())[0][1])

    async def page() -> httpx.Response:
        async with client() as them:
            return await them.post("/api/v1/alerts/view", json={"token": token})

    seen = (await page()).json()
    assert seen["ended"] is False and seen["location"]["lat"] == 12.9756
    assert 100 < seen["location"]["age_sec"] < 200 and seen["destination"] == "Home"
    assert seen["traveller_phone"] == ASHA
    await asha.put(f"{J}/{jid}/location", json=position(lat=12.98))
    assert (await page()).json()["location"]["lat"] == 12.98  # it follows

    await asha.post(f"{J}/{jid}/complete", json={})
    [(_, body)] = await texts.flush()
    assert "Location sharing for this alert has ended" in body
    over = (await page()).json()
    assert over["ended"] is True and over["location"] is None and over["traveller_phone"] is None
    assert "Home" not in str(over)
    async with client() as them:
        assert (await them.post("/api/v1/alerts/view", json={"token": "x"})).status_code == 404


@pytest.mark.parametrize("how", ["withdrawn", "removed", "replaced", "a day later"])
async def test_the_page_also_ends_when(how, asha, texts):
    priya, jid = await sharing_journey(asha, texts)
    await asha.put(f"{J}/{jid}/location", json=position())
    await asha.post(f"{J}/{jid}/sos", json={})
    token = link_token((await texts.flush())[0][1])
    other = await add_contact(asha, "Meena", "mother", "+919811111111")
    async with client() as them:
        if how == "withdrawn":
            await them.post("/api/v1/invites/withdraw", json={"token": priya["token"]})
        elif how == "removed":
            await asha.delete(f"/api/v1/contacts/{priya['id']}", params={"reassign_to": other["id"]})
        elif how == "replaced":
            async with SessionLocal() as db, db.begin():
                await db.execute(update(Journey).values(escalation_contact_id=other["id"]))
        else:
            async with SessionLocal() as db, db.begin():
                await db.execute(update(Alert).values(opened_at=datetime.now(UTC) - timedelta(hours=25)))
        page = (await them.post("/api/v1/alerts/view", json={"token": token})).json()
    assert page["ended"] is True and page["location"] is None


async def test_location_needs_both_sides_and_the_journey(asha, service, texts, places):
    _, jid = await sharing_journey(asha, texts, {**ALL, "location": False})  # the contact said no
    await asha.put(f"{J}/{jid}/location", json=position())
    await asha.post(f"{J}/{jid}/sos", json={})
    [(_, body)] = await texts.flush()
    assert "Location isn't shared for this journey" in body and "MG Road" not in body
    ctx = await context(service, jid)
    assert ctx["share_location"] is False and ctx["last_location"] is None
    async with client() as them:
        page = (await them.post("/api/v1/alerts/view", json={"token": link_token(body)})).json()
    assert page["location"] is None and page["location_shared"] is False
    assert not places


async def test_a_place_that_cant_be_named_still_gives_the_map(asha, texts, places, monkeypatch):
    def down(request):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(location, "transport", httpx.MockTransport(down))
    _, jid = await sharing_journey(asha, texts)
    await asha.put(f"{J}/{jid}/location", json=position())
    await asha.post(f"{J}/{jid}/sos", json={})
    [(_, body)] = await texts.flush()
    assert "Last known location at" in body and "Map: " in body


@pytest.mark.parametrize(
    ("place", "says"),
    [
        (None, "We don't have a location for Asha."),
        ({"label": "MG Road", "min": 2}, "Last known location: near MG Road at 10:28 PM."),
        ({"label": "MG Road", "min": 40}, "Last known location, 40 minutes ago: near MG Road."),
        ({"label": "MG Road", "min": 200}, "Last known location, 3 hours ago: near MG Road."),
        ({"label": "MG Road", "min": 2, "accuracy_m": 3000}, "Approximate area at 10:28 PM: MG Road."),
        ({"min": 2}, "Last known location at 10:28 PM is on the map."),
        ({"min": 40}, "Last known location, 40 minutes ago, is on the map."),
    ],
)
def test_how_a_location_is_worded(place, says):
    now = datetime(2026, 12, 27, 17, 0, tzinfo=UTC)  # 10:30 PM in India
    if place:
        at = now - timedelta(minutes=place.pop("min"))
        place = {"lat": 1, "lng": 1, "accuracy_m": 10, "recorded_at": at.isoformat(), **place}
    assert location.words(place, "Asha", "Asia/Kolkata", now) == says


async def test_positions_are_deleted_a_day_after_the_journey(asha, texts):
    _, jid = await sharing_journey(asha, texts)
    await asha.put(f"{J}/{jid}/location", json=position())
    await asha.post(f"{J}/{jid}/complete", json={})

    async def after(**values) -> dict | None:
        async with SessionLocal() as db, db.begin():
            await db.execute(update(Journey).values(**values))
            await retention.purge(db)
        async with SessionLocal() as db:
            return await db.scalar(select(Journey.last_location))

    now = datetime.now(UTC)
    assert await after(completed_at=now - timedelta(hours=23)) is not None
    assert await after(completed_at=now - timedelta(hours=25)) is None
    # An escalated journey nobody closes keeps no old position either.
    old = {"lat": 1, "lng": 1, "accuracy_m": 1, "recorded_at": (now - timedelta(hours=49)).isoformat()}
    assert await after(status="escalated", completed_at=None, last_location=old) is None


async def test_the_queue_holds_no_words(asha, texts):
    """Locations and links must not end up in the messages table."""
    columns = {c.name for c in SmsMessage.__table__.columns}
    assert not columns & {"body", "text", "content"}
