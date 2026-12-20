"""M5 internal API for the calling service."""

import asyncio
from datetime import UTC, datetime, timedelta

from redis.exceptions import RedisError
from sqlalchemy import update

from app.core.db import SessionLocal
from app.domain.checkins import emit_due, release_expired_leases
from app.models import CheckIn
from app.relay import relay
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


# --- stream events, checkin.due and retries ---


async def outboxRows(service) -> list[dict]:
    return (await service.get(f"{API}/outbox", params={"limit": 500})).json()


async def test_every_topic_carries_the_stream_schema(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await asha.post(f"/api/v1/journeys/{jid}/sos", json={})
    await asha.post(
        f"/api/v1/journeys/{jid}/changes",
        json={"changes": [{"type": "extend_eta", "params": {"minutes": 10}}]},
    )
    await asha.post(f"/api/v1/journeys/{jid}/cancel", json={})
    rows = await outboxRows(service)
    assert {r["topic"] for r in rows} >= {
        "journey.updated",
        "checkins.rescheduled",
        "sos.requested",
        "journey.cancelled",
    }
    for r in rows:
        p = r["payload"]
        assert set(p) == {"type", "journey_id", "check_in_id", "version", "occurred_at", "attempt"}
        assert p["type"] == r["topic"] and p["journey_id"] == jid and isinstance(p["version"], int)
        assert datetime.fromisoformat(p["occurred_at"]).tzinfo


async def test_checkin_due_is_announced_once_per_attempt(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await make_due(jid)
    for _ in range(3):  # overlapping ticks
        async with SessionLocal() as db, db.begin():
            await emit_due(db)
    due = [r for r in await outboxRows(service) if r["topic"] == "checkin.due"]
    assert len(due) == 3  # the three check-ins, once each
    assert {(r["payload"]["attempt"]) for r in due} == {0}
    assert all(r["payload"]["check_in_id"] for r in due)


async def test_retry_is_found_claimed_and_announced_after_the_gap(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await make_due(jid)
    cid = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0]["id"]
    await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w1"})
    await service.post(f"{API}/checkins/{cid}/started", json={"call_sid": "CA1"})
    miss = {
        "status": "no_answer",
        "attempt": 0,
        "call_sid": "CA1",
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    assert (await service.post(f"{API}/checkins/{cid}/outcome", json=miss)).status_code == 200

    def ids(rows):
        return [c["id"] for c in rows]

    # Inside the retry gap (default 3 min) the missed row isn't due yet and can't be claimed.
    now = {"before": datetime.now(UTC).isoformat()}
    assert cid not in ids((await service.get(f"{API}/checkins/due", params=now)).json())
    assert (await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w2"})).status_code == 409

    async with SessionLocal() as db, db.begin():  # the gap passes
        await db.execute(
            update(CheckIn)
            .where(CheckIn.id == cid)
            .values(outcome_at=datetime.now(UTC) - timedelta(minutes=5))
        )
        await emit_due(db)
        await emit_due(db)
    retry = [c for c in (await service.get(f"{API}/checkins/due", params=now)).json() if c["id"] == cid]
    assert retry and retry[0]["status"] == "no_answer" and retry[0]["attempt"] == 0
    announced = [
        r["payload"]["attempt"]
        for r in await outboxRows(service)
        if r["topic"] == "checkin.due" and r["payload"]["check_in_id"] == cid
    ]
    assert announced == [1]  # the retry's attempt, once (emit_due ran twice)

    claimed = (await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w2"})).json()
    assert claimed["status"] == "claimed" and claimed["attempt"] == 1
    assert (await service.post(f"{API}/checkins/{cid}/started", json={"call_sid": "CA2"})).json()[
        "status"
    ] == "in_progress"
    ok = {**miss, "status": "confirmed_safe", "attempt": 1, "call_sid": "CA2"}
    assert (await service.post(f"{API}/checkins/{cid}/outcome", json=ok)).json()["status"] == "confirmed_safe"
    assert (
        await service.post(f"{API}/checkins/{cid}/outcome", json=miss)
    ).status_code == 409  # stale attempt


async def test_retries_stop_at_retry_attempts(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await make_due(jid)
    cid = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0]["id"]
    for attempt in range(3):  # first call plus two retries, all missed
        r = await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w"})
        assert r.status_code == 200 and r.json()["attempt"] == attempt
        miss = {"status": "no_answer", "attempt": attempt, "occurred_at": datetime.now(UTC).isoformat()}
        await service.post(f"{API}/checkins/{cid}/started", json={"call_sid": f"CA{attempt}"})
        await service.post(f"{API}/checkins/{cid}/outcome", json=miss)
        async with SessionLocal() as db, db.begin():
            await db.execute(
                update(CheckIn)
                .where(CheckIn.id == cid)
                .values(outcome_at=datetime.now(UTC) - timedelta(minutes=5))
            )
    assert (await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w"})).status_code == 409


class FakeRedis:
    def __init__(self, failAfter: int | None = None) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.failAfter = failAfter

    async def xadd(self, name, fields, *, maxlen, approximate):
        if self.failAfter is not None and len(self.sent) >= self.failAfter:
            raise RedisError("down")
        self.sent.append((name, fields))


async def test_relay_routes_topics_and_survives_redis_outage(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await asha.post(f"/api/v1/journeys/{jid}/sos", json={})
    total = len(await outboxRows(service))

    down = FakeRedis(failAfter=1)
    assert await relay(down, 100) == 1  # first row out, then Redis fails: the rest wait
    assert await relay(down, 100) == 0
    up = FakeRedis()
    assert await relay(up, 100) == total - 1
    assert await relay(up, 100) == 0  # nothing delivered twice
    sent = down.sent + up.sent
    assert [n for n, f in sent if f["type"] == "sos.requested"] == ["voice:sos"]
    assert all(n == "voice:checkins" for n, f in sent if f["type"] != "sos.requested")
    assert len(sent) == total and all(f["event_id"] and f["journey_id"] == jid for _, f in sent)
