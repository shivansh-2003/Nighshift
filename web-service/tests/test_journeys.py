"""M3 journey form, changes and undo; M4 dashboard listing; isolation and concurrency."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.api.journeys import stream_signal
from app.core.db import SessionLocal
from app.domain import journeys
from app.models import CheckIn
from tests.conftest import add_contact, client, start_journey

API = "/api/v1/journeys"


def minutes_after(start: str, times: list[str]) -> list[int]:
    t0 = datetime.fromisoformat(start)
    return [round((datetime.fromisoformat(t) - t0) / timedelta(minutes=1)) for t in times]


def pending(detail: dict) -> list[str]:
    return [c["due_at"] for c in detail["checkins"] if c["status"] == "pending"]


def kinds(detail: dict) -> list[tuple[str, str]]:
    return [(e["kind"], e["provenance"]) for e in detail["events"]]


async def test_draft_missing_fields_and_defaults(asha):
    r = await asha.post(f"{API}/drafts", json={"origin_label": "Office"})
    assert r.status_code == 201
    draft = r.json()
    assert draft["missing_fields"] == ["destination_label", "expected_duration_min", "escalation_contact_id"]
    assert draft["defaults_applied"] == {
        "checkin_interval_min": 15,
        "checkin_count": 3,
        "retry_attempts": 2,
        "share_location": False,
    }

    jid, v = draft["journey"]["id"], draft["journey"]["version"]
    r = await asha.post(f"{API}/{jid}/confirm")
    assert r.status_code == 422 and r.json()["missing_fields"] == draft["missing_fields"]

    r = await asha.patch(
        f"{API}/{jid}/draft",
        json={"destination_label": "Home", "expected_duration_min": 30, "base_version": v},
    )
    assert r.json()["missing_fields"] == ["escalation_contact_id"]
    r = await asha.post(f"{API}/{jid}/confirm")
    assert r.status_code == 422 and r.json()["detail"].startswith("Add an emergency contact")

    assert (await asha.delete(f"{API}/{jid}/draft")).status_code == 204
    assert (await asha.get(f"{API}/{jid}")).status_code == 404


async def test_acceptance_office_to_home(asha):
    """§11 M3: check-ins at +15/+30/+45; extend reschedules; contact change needs confirm; undo; log."""
    priya = await add_contact(asha)
    mom = await add_contact(asha, "Meena", "mother", "+919811111111")
    detail = await start_journey(asha, priya["id"])
    j = detail["journey"]
    assert j["status"] == "active" and j["created_via"] == "form"
    assert minutes_after(j["start_at"], pending(detail)) == [15, 30, 45]
    assert detail["next_checkin_at"] == pending(detail)[0]
    assert kinds(detail) == [
        ("journey_created", "user_confirmed"),
        ("journey_confirmed", "user_confirmed"),
        ("journey_started", "system_generated"),
    ]

    # Extend by 20: applied now, remaining check-ins rescheduled.
    r = await asha.post(
        f"{API}/{j['id']}/changes",
        json={"changes": [{"type": "extend_eta", "params": {"minutes": 20}}], "base_version": j["version"]},
    )
    assert r.status_code == 200 and r.json()["proposal"] is None
    detail = (await asha.get(f"{API}/{j['id']}")).json()
    arrival = datetime.fromisoformat(detail["journey"]["expected_arrival_at"])
    assert arrival - datetime.fromisoformat(j["expected_arrival_at"]) == timedelta(minutes=20)
    assert sum(c["status"] == "superseded" for c in detail["checkins"]) == 3 and len(pending(detail)) == 3

    # Contact change needs explicit confirmation.
    r = await asha.post(
        f"{API}/{j['id']}/changes",
        json={"changes": [{"type": "set_escalation_contact", "params": {"contact_id": mom["id"]}}]},
    )
    proposal = r.json()["proposal"]
    assert r.json()["applied_now"] == [] and proposal["status"] == "proposed"
    detail = (await asha.get(f"{API}/{j['id']}")).json()
    assert (
        detail["journey"]["escalation_contact_id"] == priya["id"]
        and detail["proposal"]["id"] == proposal["id"]
    )

    r = await asha.post(f"{API}/{j['id']}/proposals/{proposal['id']}/apply")
    assert r.json()["journey"]["escalation_contact_id"] == mom["id"] and r.json()["proposal"] is None
    assert r.json()["escalation_contact"]["name"] == "Meena"

    # Undo restores the previous contact.
    r = await asha.post(f"{API}/{j['id']}/revert-last-change")
    assert r.json()["journey"]["escalation_contact_id"] == priya["id"]
    # Undo again restores the original ETA.
    r = await asha.post(f"{API}/{j['id']}/revert-last-change")
    assert r.json()["journey"]["expected_arrival_at"] == j["expected_arrival_at"]
    assert (await asha.post(f"{API}/{j['id']}/revert-last-change")).status_code == 409

    assert kinds(r.json())[3:] == [
        ("eta_extended", "user_confirmed"),
        ("escalation_contact_changed", "user_confirmed"),
        ("change_reverted", "user_confirmed"),
        ("change_reverted", "user_confirmed"),
    ]

    # A second active journey is refused.
    draft = (
        await asha.post(
            f"{API}/drafts",
            json={
                "origin_label": "A",
                "destination_label": "B",
                "expected_duration_min": 30,
                "escalation_contact_id": priya["id"],
            },
        )
    ).json()
    r = await asha.post(f"{API}/{draft['journey']['id']}/confirm")
    assert r.status_code == 409 and "already have an active journey" in r.json()["detail"]


async def test_mixed_change_set_applies_part_and_holds_part(asha):
    priya = await add_contact(asha)
    mom = await add_contact(asha, "Meena", "mother", "+919811111111")
    j = (await start_journey(asha, priya["id"]))["journey"]
    r = await asha.post(
        f"{API}/{j['id']}/changes",
        json={
            "utterance": "My cab is taking a different road. Give me 20 more minutes, and if I don't answer, call my mom.",
            "changes": [
                {"type": "report_route_change", "params": {"note": "Cab took a different road"}},
                {"type": "extend_eta", "params": {"minutes": 20}},
                {"type": "set_escalation_contact", "params": {"contact_id": mom["id"]}},
            ],
        },
    )
    body = r.json()
    assert [c["type"] for c in body["applied_now"]] == ["report_route_change", "extend_eta"]
    assert [c["type"] for c in body["proposal"]["changes"]] == ["set_escalation_contact"]
    detail = (await asha.get(f"{API}/{j['id']}")).json()
    assert ("route_change_reported", "user_reported") in kinds(detail)
    assert detail["journey"]["status"] == "active"

    # Rejecting leaves the contact alone; a stale proposal can't be applied.
    pid = body["proposal"]["id"]
    assert (await asha.post(f"{API}/{j['id']}/proposals/{pid}/reject")).status_code == 204
    assert (await asha.post(f"{API}/{j['id']}/proposals/{pid}/apply")).status_code == 409


async def test_travel_mode_change_never_ends_the_journey(asha):
    priya = await add_contact(asha)
    j = (await start_journey(asha, priya["id"]))["journey"]
    r = await asha.post(
        f"{API}/{j['id']}/changes",
        json={
            "changes": [
                {"type": "report_travel_mode", "params": {"travel_mode": "auto", "note": "Off the metro"}}
            ]
        },
    )
    assert r.json()["journey"]["status"] == "active" and r.json()["journey"]["travel_mode"] == "auto"


async def test_complete_by_change_needs_confirmation(asha):
    priya = await add_contact(asha)
    j = (await start_journey(asha, priya["id"]))["journey"]
    r = await asha.post(f"{API}/{j['id']}/changes", json={"changes": [{"type": "complete_journey"}]})
    assert r.json()["journey"]["status"] == "active"
    detail = (await asha.post(f"{API}/{j['id']}/proposals/{r.json()['proposal']['id']}/apply")).json()
    assert detail["journey"]["status"] == "completed"
    assert {c["status"] for c in detail["checkins"]} == {"skipped"}


async def test_pause_checkins(asha):
    priya = await add_contact(asha)
    j = (await start_journey(asha, priya["id"], checkin_interval_min=5, checkin_count=6))["journey"]
    r = await asha.post(
        f"{API}/{j['id']}/changes", json={"changes": [{"type": "pause_checkins", "params": {"minutes": 15}}]}
    )
    detail = (await asha.post(f"{API}/{j['id']}/proposals/{r.json()['proposal']['id']}/apply")).json()
    assert len(pending(detail)) == 4  # +5/+10/+15 collapsed into one at +15ish, then +20/+25/+30


async def test_version_conflict_returns_current_journey(asha):
    priya = await add_contact(asha)
    j = (await start_journey(asha, priya["id"]))["journey"]
    r = await asha.post(
        f"{API}/{j['id']}/changes",
        headers={"If-Match": str(j["version"] - 1)},
        json={"changes": [{"type": "extend_eta", "params": {"minutes": 5}}]},
    )
    assert r.status_code == 409 and r.json()["journey"]["version"] == j["version"]


async def test_state_machine_through_the_api(asha):
    priya = await add_contact(asha)
    start = (datetime.now().astimezone() + timedelta(hours=2)).isoformat()
    detail = await start_journey(asha, priya["id"], start_at=start)
    jid = detail["journey"]["id"]
    assert detail["journey"]["status"] == "scheduled"
    assert (await asha.post(f"{API}/{jid}/confirm")).status_code == 409  # already confirmed
    assert (await asha.post(f"{API}/{jid}/complete")).status_code == 409  # scheduled can't complete
    assert (await asha.patch(f"{API}/{jid}/draft", json={"origin_label": "x"})).status_code == 409
    r = await asha.post(f"{API}/{jid}/cancel", json={"reason": "plans changed"})
    assert r.json()["journey"]["status"] == "cancelled" and {c["status"] for c in r.json()["checkins"]} == {
        "skipped"
    }
    assert (await asha.post(f"{API}/{jid}/cancel")).status_code == 409
    assert (
        await asha.post(
            f"{API}/{jid}/changes", json={"changes": [{"type": "extend_eta", "params": {"minutes": 5}}]}
        )
    ).status_code == 409


async def test_scheduled_journey_starts_when_due(asha):
    priya = await add_contact(asha)
    start = (datetime.now().astimezone() + timedelta(minutes=10)).isoformat()
    jid = (await start_journey(asha, priya["id"], start_at=start))["journey"]["id"]
    async with SessionLocal() as db, db.begin():
        await db.execute(journeys.update(journeys.Journey).values(start_at=journeys.now()))
        assert await journeys.start_due_journeys(db) == 1
    assert (await asha.get(f"{API}/{jid}")).json()["journey"]["status"] == "active"


async def test_defaults_never_change_existing_journeys(asha):
    priya = await add_contact(asha)
    j = (await start_journey(asha, priya["id"]))["journey"]
    await asha.put(
        "/api/v1/me/journey-defaults",
        json={
            "checkin_interval_min": 30,
            "checkin_count": 1,
            "retry_attempts": 0,
            "retry_gap_min": 1,
            "default_contact_id": None,
            "share_location": False,
        },
    )
    assert (await asha.get(f"{API}/{j['id']}")).json()["journey"]["checkin_interval_min"] == 15


async def test_cross_user_access_is_404(asha, ravi):
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    for method, path in [
        ("get", f"{API}/{jid}"),
        ("post", f"{API}/{jid}/cancel"),
        ("post", f"{API}/{jid}/complete"),
        ("post", f"{API}/{jid}/sos"),
        ("post", f"{API}/{jid}/revert-last-change"),
    ]:
        assert (await getattr(ravi, method)(path)).status_code == 404, path
    # Ravi can't make Asha's contact his escalation contact either.
    r = await ravi.post(f"{API}/drafts", json={"escalation_contact_id": priya["id"]})
    assert r.status_code == 404


async def test_dashboard_lists_and_sos(asha):
    priya = await add_contact(asha)
    active = (await start_journey(asha, priya["id"]))["journey"]
    assert (await asha.get(f"{API}/active")).json()["id"] == active["id"]
    later = (datetime.now().astimezone() + timedelta(hours=3)).isoformat()
    scheduled = (await start_journey(asha, priya["id"], start_at=later))["journey"]
    current = (await asha.get(f"{API}?status=active,scheduled")).json()["items"]
    assert {j["id"] for j in current} == {active["id"], scheduled["id"]}
    assert all(j["next_checkin_at"] for j in current)

    r = await asha.post(f"{API}/{active['id']}/sos", json={"note": "someone is following me"})
    assert r.json()["recorded"] and "alerting Priya" in r.json()["message"] and "112" in r.json()["message"]
    events = (await asha.get(f"{API}/{active['id']}")).json()["events"]
    assert events[-1]["kind"] == "help_requested" and events[-1]["provenance"] == "user_reported"

    await asha.post(f"{API}/{active['id']}/complete")
    history = (await asha.get(f"{API}?status=history")).json()
    assert [j["status"] for j in history["items"]] == ["completed"] and history["next_cursor"] is None
    assert (await asha.get(f"{API}/active")).json() is None


# --- If-Match, the confirm race and the live signal ---


async def test_if_match_guards_every_mutating_journey_endpoint(asha):
    priya = await add_contact(asha)
    j = (await start_journey(asha, priya["id"]))["journey"]
    stale = {"If-Match": str(j["version"] + 5)}
    assert (await asha.post(f"{API}/{j['id']}/complete", headers=stale)).status_code == 409
    assert (await asha.post(f"{API}/{j['id']}/cancel", headers=stale)).status_code == 409
    assert (await asha.post(f"{API}/{j['id']}/revert-last-change", headers=stale)).status_code == 409
    r = await asha.post(
        f"{API}/{j['id']}/changes",
        json={"changes": [{"type": "change_destination", "params": {"destination_label": "Mall"}}]},
    )
    pid = r.json()["proposal"]["id"]
    assert (await asha.post(f"{API}/{j['id']}/proposals/{pid}/apply", headers=stale)).status_code == 409
    assert (
        await asha.post(f"{API}/{j['id']}/complete", headers={"If-Match": str(j["version"])})
    ).status_code == 200


async def test_two_confirms_racing_start_only_one_journey(asha):
    priya = await add_contact(asha)
    body = {
        "origin_label": "A",
        "destination_label": "B",
        "expected_duration_min": 30,
        "escalation_contact_id": priya["id"],
    }
    drafts = [(await asha.post(f"{API}/drafts", json=body)).json()["journey"]["id"] for _ in range(2)]
    codes = await asyncio.gather(*(asha.post(f"{API}/{d}/confirm") for d in drafts))
    assert sorted(r.status_code for r in codes) == [200, 409]
    assert (await asha.get(f"{API}/active")).json()["status"] == "active"


async def test_stream_needs_sign_in_and_signal_sees_check_in_changes(asha, service):
    async with client() as anonymous:
        assert (await anonymous.get(f"{API}/stream")).status_code == 401
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    userId = (await asha.get("/api/v1/auth/me")).json()["id"]

    async def signal():
        async with SessionLocal() as db:
            return await stream_signal(db, uuid.UUID(userId))

    before = await signal()
    assert await signal() == before  # quiet: nothing to announce
    async with SessionLocal() as db, db.begin():
        await db.execute(update(CheckIn).where(CheckIn.journey_id == jid).values(due_at=datetime.now(UTC)))
    cid = (
        await service.get("/internal/v1/checkins/due", params={"before": datetime.now(UTC).isoformat()})
    ).json()[0]["id"]
    afterDue = await signal()
    assert afterDue != before
    await service.post(f"/internal/v1/checkins/{cid}/claim", json={"worker_id": "w"})  # "calling you now"
    afterClaim = await signal()
    assert afterClaim != afterDue
    await service.post(f"/internal/v1/checkins/{cid}/started", json={"call_sid": "CA1"})
    assert await signal() != afterClaim
