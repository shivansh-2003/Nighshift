"""M5 internal API for the calling service."""

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from redis.exceptions import RedisError
from sqlalchemy import func, select, update

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.logs import JsonFormatter
from app.domain import retention
from app.domain.checkins import emit_due, fail_stuck, release_expired_leases
from app.main import build
from app.models import CheckIn, Journey, OutboxEvent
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
    early = await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w1"})
    assert early.status_code == 409 and "isn't due yet" in early.json()["detail"]
    await make_due(jid)
    assert (
        await service.post(
            f"{API}/checkins/{cid}/outcome",
            json={"status": "no_answer", "attempt": 0, "occurred_at": datetime.now(UTC).isoformat()},
        )
    ).status_code == 409  # never claimed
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


# --- safety rules, guards, idempotency, deployment split ---


async def eventsOf(asha, jid: str, kind: str) -> list[dict]:
    return [e for e in (await asha.get(f"/api/v1/journeys/{jid}")).json()["events"] if e["kind"] == kind]


async def test_escalate_is_idempotent_for_the_same_reason(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    first = await service.post(f"{API}/journeys/{jid}/escalate", json={"reason": "missed_checkins"})
    again = await service.post(f"{API}/journeys/{jid}/escalate", json={"reason": "missed_checkins"})
    assert first.status_code == again.status_code == 200 and again.json()["journey"]["status"] == "escalated"
    assert len(await eventsOf(asha, jid, "escalated")) == 1
    assert (await service.post(f"{API}/journeys/{jid}/escalate", json={"reason": "sos"})).status_code == 409


async def test_sos_only_on_open_journeys_and_repeats_fold(asha, service):
    priya = await add_contact(asha)
    draft = (await asha.post("/api/v1/journeys/drafts", json={"origin_label": "A"})).json()["journey"]["id"]
    refused = await asha.post(f"/api/v1/journeys/{draft}/sos", json={})
    assert refused.status_code == 409 and "112" in refused.json()["detail"]

    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    assert (await asha.post(f"/api/v1/journeys/{jid}/sos", json={})).status_code == 200
    assert (await service.post(f"{API}/journeys/{jid}/sos", json={"note": "again"})).status_code == 200
    sos = [r for r in (await service.get(f"{API}/outbox")).json() if r["topic"] == "sos.requested"]
    assert len(sos) == 1 and sos[0]["payload"]["version"] >= 1  # the repeat is folded
    helped = await eventsOf(asha, jid, "help_requested")
    assert [e["data"]["folded"] for e in helped] == [False, True]  # but still logged

    await asha.post(f"/api/v1/journeys/{jid}/complete")
    assert (await asha.post(f"/api/v1/journeys/{jid}/sos", json={})).status_code == 409


async def test_stuck_calls_fail_and_become_retryable(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await make_due(jid)
    cid = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0]["id"]
    await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w"})
    await service.post(f"{API}/checkins/{cid}/started", json={"call_sid": "CA1"})
    async with SessionLocal() as db, db.begin():
        await fail_stuck(db)  # just started: left alone
    assert (await service.get(f"{API}/journeys/{jid}/call-context")).json()["checkins"][0][
        "status"
    ] == "in_progress"
    async with SessionLocal() as db, db.begin():
        await db.execute(
            update(CheckIn)
            .where(CheckIn.id == cid)
            .values(updated_at=datetime.now(UTC) - timedelta(minutes=20))
        )
        await fail_stuck(db)
    assert (await service.get(f"{API}/journeys/{jid}/call-context")).json()["checkins"][0][
        "status"
    ] == "failed"
    assert (await eventsOf(asha, jid, "checkin_missed"))[0]["data"]["stuck"] is True


async def test_outcome_after_the_journey_ended_is_stored(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await make_due(jid)
    cid = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0]["id"]
    await service.post(f"{API}/checkins/{cid}/claim", json={"worker_id": "w"})
    await asha.post(f"/api/v1/journeys/{jid}/complete")  # the traveller got home while the call was claimed
    body = {"status": "confirmed_safe", "attempt": 0, "occurred_at": datetime.now(UTC).isoformat()}
    r = await service.post(f"{API}/checkins/{cid}/outcome", json=body)
    assert r.status_code == 200 and r.json()["status"] == "confirmed_safe"
    assert (await asha.get(f"/api/v1/journeys/{jid}")).json()["journey"]["status"] == "completed"


async def test_call_context_on_a_draft_is_409_not_500(asha, service):
    draft = (await asha.post("/api/v1/journeys/drafts", json={"origin_label": "A"})).json()["journey"]["id"]
    assert (await service.get(f"{API}/journeys/{draft}/call-context")).status_code == 409


async def test_idempotency_key_replays_and_rejects_a_different_body(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    ev = {"kind": "contact_sms_sent", "provenance": "system_generated", "summary": "SMS sent."}
    headers = {"Idempotency-Key": "CA1:sms"}
    first = await service.post(f"{API}/journeys/{jid}/events", json=ev, headers=headers)
    again = await service.post(f"{API}/journeys/{jid}/events", json=ev, headers=headers)
    assert first.status_code == again.status_code == 201 and again.headers["Idempotent-Replay"] == "true"
    assert len(await eventsOf(asha, jid, "contact_sms_sent")) == 1
    other = await service.post(
        f"{API}/journeys/{jid}/events", json={**ev, "summary": "different"}, headers=headers
    )
    assert other.status_code == 422
    await service.post(f"{API}/journeys/{jid}/events", json=ev)  # no key: not deduplicated
    await service.post(f"{API}/journeys/{jid}/events", json=ev)
    assert len(await eventsOf(asha, jid, "contact_sms_sent")) == 3

    failing = {"Idempotency-Key": "CA1:bad"}
    bad = {**ev, "kind": "x"}  # invalid: 422 is not stored, so a corrected retry can reuse the key
    assert (await service.post(f"{API}/journeys/{jid}/events", json=bad, headers=failing)).status_code == 422
    assert (await service.post(f"{API}/journeys/{jid}/events", json=ev, headers=failing)).status_code == 201


async def test_each_deployment_serves_only_its_own_routes():
    async def status(app, path, **kw):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            return (await c.get(path, **kw)).status_code

    publicOnly, internalOnly = build(serveInternal=False), build(servePublic=False)
    auth = {"headers": {"Authorization": "Bearer test-token"}}
    assert await status(publicOnly, "/internal/v1/outbox", **auth) == 404
    assert await status(internalOnly, "/internal/v1/outbox", **auth) == 200
    assert await status(internalOnly, "/api/v1/auth/me") == 404
    assert await status(publicOnly, "/api/v1/auth/me") == 401


# --- observability and retention ---


async def test_readyz_reports_outbox_lag_and_metrics_need_the_token(asha, service):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    await asha.post(f"/api/v1/journeys/{jid}/sos", json={})
    async with client() as anonymous:
        ready = await anonymous.get("/readyz")
        assert (await anonymous.get("/metrics")).status_code == 401
    assert ready.status_code == 200 and ready.json()["outbox"]["undelivered"] >= 2
    assert ready.json()["outbox"]["oldest_sos_sec"] >= 0
    await service.post(
        f"{API}/checkins/{uuid.uuid4()}/claim", json={"worker_id": "w"}
    )  # unknown: 404, not a conflict
    cid = (await service.get(f"{API}/checkins/due", params={"before": soon()})).json()[0]["id"]
    await service.post(
        f"{API}/checkins/{cid}/claim", json={"worker_id": "w"}
    )  # not due yet: counted conflict
    text = (await service.get("/metrics")).text
    assert "nightshift_outbox_undelivered" in text and "nightshift_claim_conflicts_total" in text


def test_logs_are_json_with_phone_numbers_masked():
    record = logging.LogRecord("t", logging.INFO, "f", 1, "called %s", ("+91 98765 43210",), None)
    line = json.loads(JsonFormatter().format(record))
    assert line["msg"] == "called [phone]" and line["level"] == "INFO" and "request_id" in line


async def test_request_id_is_echoed(asha):
    r = await asha.get("/healthz", headers={"X-Request-ID": "abc123"})
    assert r.headers["x-request-id"] == "abc123"
    assert len((await asha.get("/healthz")).headers["x-request-id"]) == 32


async def test_retention_clears_old_call_detail_and_delivered_events(asha, monkeypatch):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    old = datetime.now(UTC) - timedelta(days=100)
    async with SessionLocal() as db, db.begin():
        await db.execute(
            update(CheckIn)
            .where(CheckIn.journey_id == jid, CheckIn.seq == 1)
            .values(outcome_at=old, outcome_detail={"t": "hi"})
        )
        await db.execute(update(OutboxEvent).values(delivered_at=datetime.now(UTC) - timedelta(days=30)))
        db.add(OutboxEvent(topic="journey.updated", payload={}))  # undelivered: must stay
        await retention.purge(db)
    async with SessionLocal() as db:
        assert (
            await db.scalar(select(CheckIn.outcome_detail).where(CheckIn.journey_id == jid, CheckIn.seq == 1))
        ) is None
        assert await db.scalar(select(func.count()).select_from(OutboxEvent)) == 1

    await asha.post(f"/api/v1/journeys/{jid}/complete")
    monkeypatch.setattr(settings, "journey_retention_days", 30)
    async with SessionLocal() as db, db.begin():
        await db.execute(update(Journey).where(Journey.id == jid).values(updated_at=old))
        await retention.purge(db)
    assert (await asha.get(f"/api/v1/journeys/{jid}")).status_code == 404
