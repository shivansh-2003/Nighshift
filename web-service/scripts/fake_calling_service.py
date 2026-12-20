"""Stand-in for the iteration 3 calling service, for local testing.

Polls due check-ins, claims each, pretends to call, posts a random outcome, and escalates a journey
after a check-in's retries are all missed. Run:  uv run python scripts/fake_calling_service.py
"""

import argparse
import asyncio
import random
import uuid
from datetime import UTC, datetime

import httpx

OUTCOMES = ["confirmed_safe"] * 6 + ["no_answer", "unreachable", "failed", "uncertain"]
MISSED = {"no_answer", "unreachable", "failed", "uncertain"}


def now() -> str:
    return datetime.now(UTC).isoformat()


async def handle(api: httpx.AsyncClient, checkin: dict, worker: str) -> None:
    r = await api.post(f"/checkins/{checkin['id']}/claim", json={"worker_id": worker, "lease_sec": 60})
    if r.status_code == 409:
        print(f"skip {checkin['id'][:8]}: {r.json()['detail']}")
        return
    # Re-read the journey before calling (it may have been cancelled or changed).
    ctx = (await api.get(f"/journeys/{checkin['journey_id']}/call-context")).json()
    if ctx["status"] != "active":
        return
    retries = ctx["retry_policy"]["retry_attempts"]
    for attempt in range(retries + 1):
        sid = f"CA{uuid.uuid4().hex[:16]}"
        await api.post(f"/checkins/{checkin['id']}/started", json={"call_sid": sid})
        status = random.choice(OUTCOMES)
        await api.post(
            f"/checkins/{checkin['id']}/outcome",
            json={"status": status, "attempt": attempt, "call_sid": sid, "occurred_at": now()},
        )
        print(f"journey {ctx['journey_id'][:8]} check-in {checkin['seq']} attempt {attempt}: {status}")
        if status not in MISSED:
            return
    r = await api.post(f"/journeys/{ctx['journey_id']}/escalate", json={"reason": "missed_checkins"})
    print(f"journey {ctx['journey_id'][:8]} escalated ({r.status_code})")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000/internal/v1")
    parser.add_argument("--token", default="dev-token-1")
    parser.add_argument("--every", type=float, default=5, help="seconds between polls")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    worker, cursor = f"fake-{uuid.uuid4().hex[:6]}", 0
    async with httpx.AsyncClient(
        base_url=args.base, headers={"Authorization": f"Bearer {args.token}"}
    ) as api:
        while True:
            for item in (await api.get("/outbox", params={"after": cursor})).json():
                cursor = item["id"]
                if item["topic"] in ("journey.cancelled", "sos.requested"):
                    print(f"outbox: {item['topic']} {item['payload']}")
            for checkin in (await api.get("/checkins/due", params={"before": now()})).json():
                await handle(api, checkin, worker)
            if args.once:
                return
            await asyncio.sleep(args.every)


if __name__ == "__main__":
    asyncio.run(main())
