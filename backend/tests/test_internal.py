"""M5 internal API for the calling service."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.db import SessionLocal
from app.domain.checkins import release_expired_leases
from app.models import CheckIn
from tests.conftest import add_contact, client, start_journey

API = "/internal/v1"


def soon() -> str:
    return (datetime.now(UTC) + timedelta(hours=2)).isoformat()


async def make_due(journey_id: str) -> None:
    async with SessionLocal() as db, db.begin():
        await db.execute(
            update(CheckIn).where(CheckIn.journey_id == journey_id).values(due_at=datetime.now(UTC))
        )


async def test_requires_service_token(asha):
    async with client() as c:
        assert (await c.get(f"{API}/outbox")).status_code == 401
        c.headers["Authorization"] = "Bearer wrong"
        assert (await c.get(f"{API}/outbox")).status_code == 401
        # A traveller's cookies don't open the internal API.
        assert (await asha.get(f"{API}/outbox")).status_code == 401


async def test_due_claim_outcome_flow(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    assert (
        await service.get(f"{API}/checkins/due", params={"before": datetime.now(UTC).isoformat()})
    ).json() == []
    due = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()
    assert [c["seq"] for c in due] == [1, 2, 3]

    cid = due[0]["id"]
    r = await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w1", "lease_sec": 30})
    assert r.json()["status"] == "claimed" and r.json()["claimed_by"] == "w1"
    taken = await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w2"})
    assert taken.status_code == 409
    assert taken.json()["status"] == 409 and taken.json()["checkin_status"] == "claimed"  # RFC 9457 shape
    assert (await service.post(f"{API}/checkins/{cid}/started", json={"call_sid": "CA1"})).json()[
        "status"
    ] == "in_progress"

    outcome = {
        "status": "no_answer",
        "attempt": 0,
        "call_sid": "CA1",
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    first = await service.post(f"{API}/checkins/{cid}/outcome", json=outcome)
    again = await service.post(f"{API}/checkins/{cid}/outcome", json=outcome)
    assert first.status_code == again.status_code == 200 and first.json() == again.json()
    retry = {**outcome, "status": "confirmed_safe", "attempt": 1, "call_sid": "CA2"}
    assert (await service.post(f"{API}/checkins/{cid}/outcome", json=retry)).json()[
        "status"
    ] == "confirmed_safe"
    assert (
        await service.post(f"{API}/checkins/{cid}/outcome", json=outcome)
    ).status_code == 409  # older attempt

    events = (await asha.get(f"/api/v1/journeys/{jid}")).json()["events"]
    logged = [
        (e["kind"], e["actor"], e["data"].get("status")) for e in events if e["kind"].startswith("checkin")
    ]
    assert logged == [
        ("checkin_missed", "calling_service", "no_answer"),
        ("checkin_confirmed_safe", "calling_service", "confirmed_safe"),
    ]

    ctx = (await service.get(f"{API}/journeys/{jid}/call-context")).json()
    assert ctx["traveller"]["name"] == "Asha" and ctx["escalation_contact"]["relationship"] == "sister"
    assert ctx["escalation_contact"]["consent_status"] is None and ctx["last_confirmed_checkin_at"]
    assert ctx["retry_policy"] == {"retry_attempts": 2, "retry_gap_min": 3}


async def test_claim_is_atomic(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await make_due(jid)
    cid = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0]["id"]
    async with client() as other:
        other.headers["Authorization"] = "Bearer test-token"
        results = await asyncio.gather(
            *[
                c.post(f"{API}/checkins/{cid}/claim", json={"worker_id": w})
                for c, w in ((service, "a"), (other, "b"))
            ]
        )
    assert sorted(r.status_code for r in results) == [200, 409]


async def test_expired_lease_returns_to_pending(asha, service):
    priya = await add_contact(asha)
    await start_journey(asha, priya["id"])
    cid = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0]["id"]
    await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w1", "lease_sec": 10})
    async with SessionLocal() as db, db.begin():
        await db.execute(update(CheckIn).where(CheckIn.id == cid).values(lease_expires_at=datetime.now(UTC)))
        await release_expired_leases(db)
    assert (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0][
        "status"
    ] == "pending"


async def test_cancelled_journeys_are_never_called(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    cid = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0]["id"]
    await asha.post(f"/api/v1/journeys/{jid}/cancel")
    assert (await service.get(f"{API}/checkins/due", params={"before": soon()})).json() == []
    assert (await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w"})).status_code == 409

    topics = [o["topic"] for o in (await service.get(f"{API}/outbox")).json()]
    assert topics[-1] == "journey.cancelled"
    after = (await service.get(f"{API}/outbox")).json()[-1]["id"]
    assert (await service.get(f"{API}/outbox", params={"after": after})).json() == []


async def test_escalate_changes_and_events(asha, service):
    priya = await add_contact(asha)
    mom = await add_contact(asha, "Meena", "mother", "+919811111111")
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]

    r = await service.post(
        f"{API}/journeys/{jid}/changes",
        json={
            "changes": [
                {"type": "extend_eta", "params": {"minutes": 10}},
                {"type": "set_escalation_contact", "params": {"contact_id": mom["id"]}},
            ]
        },
    )
    assert [c["type"] for c in r.json()["applied_now"]] == ["extend_eta"]
    pid = r.json()["proposal"]["id"]
    assert (await service.post(f"{API}/journeys/{jid}/proposals/{pid}/apply")).json()["journey"][
        "escalation_contact_id"
    ] == mom["id"]

    r = await service.post(f"{API}/journeys/{jid}/escalate", json={"reason": "missed_checkins"})
    assert r.json()["journey"]["status"] == "escalated"
    assert (await asha.get("/api/v1/journeys/active")).json()["status"] == "escalated"
    assert (
        await service.post(
            f"{API}/journeys/{jid}/events",
            json={"kind": "contact_sms_sent", "provenance": "system_generated", "summary": "Texted Meena."},
        )
    ).status_code == 201

    # The traveller can still finish an escalated journey; the escalation stays in the log.
    detail = (await asha.post(f"/api/v1/journeys/{jid}/complete")).json()
    assert detail["journey"]["status"] == "completed"
    log = [(e["kind"], e["actor"]) for e in detail["events"]]
    assert ("escalated", "calling_service") in log and ("contact_sms_sent", "calling_service") in log
    assert ("escalation_contact_changed", "traveller_voice_call") in log
