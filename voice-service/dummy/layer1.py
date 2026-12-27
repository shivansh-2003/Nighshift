"""A stand-in for the web app: answers the dialer's seven requests from made-up journeys (docs/INTERNAL_API.md).

It keeps the rules the dialer relies on: one worker per check-in, a claim that runs out, the wait between calls, and
keys that make a repeated request a no-op. Every change is saved in Redis before it is answered, so a restarted
campaign carries on. Phone numbers are never saved: they come with the command each time.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from agent.facts import MISSED
from dialer.store import KEEP_S
from dummy import SCENARIOS, asIfNow

CAMPAIGNS: dict[str, dict] = json.loads(Path(__file__).with_name("campaigns.json").read_text())
EVENT_FOR = {"confirmed_safe": "checkin_confirmed_safe", "help_requested": "help_requested"}

Run = dict[str, Any]  # one campaign under way: its call-context, and what the web app keeps besides


def now() -> datetime:
    return datetime.fromtimestamp(time.time(), UTC)


async def openRun(redis: Any, rules: dict, traveller: str, contact: str) -> Run:
    """The unfinished run of these rules for these two people, or a new one."""
    who = hashlib.sha256(json.dumps([rules, traveller, contact], sort_keys=True).encode()).hexdigest()
    key = f"campaign:{who[:16]}"
    if saved := await redis.get(key):
        run = json.loads(saved)
    else:
        context = asIfNow(SCENARIOS[rules["scenario"]], now())["callContext"]
        context["journey_id"] = str(uuid.uuid4())
        context["escalation_contact"]["id"] = str(uuid.uuid4())
        context["checkins"][-1] |= {"id": str(uuid.uuid4()), "due_at": now().isoformat(), "status": "pending"}
        context["retry_policy"] = {
            "retry_attempts": rules["callAttempts"] - 1,  # the web app counts the calls after the first
            "retry_gap_min": rules["retryGapMin"],
            "time_limit_min": rules["timeLimitMin"],
        }
        run = {"key": key, "context": context, "attempt": 0, "outcomeAt": 0, "leaseUntil": 0, "answers": {}}
    run["context"]["traveller"]["phone_e164"] = traveller
    run["context"]["escalation_contact"]["phone_e164"] = contact
    return run


def withoutPhones(run: Run) -> Run:
    context = run["context"]
    hidden = {who: {**context[who], "phone_e164": None} for who in ("traveller", "escalation_contact")}
    return {**run, "context": {**context, **hidden}}


class Layer1:
    """Pass `handle` to NightShiftApi as httpx.MockTransport(handle)."""

    def __init__(self, redis: Any, runs: list[Run], say: Callable[[str], None] = print) -> None:
        self.redis, self.runs, self.say = redis, runs, say
        self.ready = asyncio.Event()  # nobody is rung before this is set: the dialer waits for its first answer

    async def handle(self, request: httpx.Request) -> httpx.Response:
        await self.ready.wait()
        wanted, action = request.url.path.split("/")[-2:]
        for run in self.runs:  # a worker claimed it and never rang: free it again
            if self.checkIn(run)["status"] == "claimed" and run["leaseUntil"] < time.time():
                self.checkIn(run)["status"] = "pending"
        if action == "due":
            due = [run for run in self.runs if self.claimable(run)]
            rows = [{"id": self.checkIn(run)["id"], "journey_id": run["context"]["journey_id"]} for run in due]
            return httpx.Response(200, json=rows)
        ids = {i: run for run in self.runs for i in (run["context"]["journey_id"], self.checkIn(run)["id"])}
        if not (run := ids.get(wanted)):
            return httpx.Response(404, text="not in this campaign")
        if action == "call-context":
            return httpx.Response(200, json=run["context"])

        body, key = json.loads(request.content), request.headers.get("Idempotency-Key")
        if key in run["answers"]:
            sent, answer = run["answers"][key]
            return httpx.Response(200, json=answer) if sent == body else httpx.Response(422, text="different request")
        change = {"claim": self.claim, "started": self.started, "outcome": self.outcome, "escalate": self.escalate}
        answer = (change | {"events": self.event})[action](run, body)
        if answer is None:
            return httpx.Response(409, text=f"{action} not possible now")
        if key:
            run["answers"][key] = [body, answer]
        await self.redis.set(run["key"], json.dumps(withoutPhones(run)), ex=KEEP_S)
        return httpx.Response(200, json=answer)

    async def forget(self) -> None:
        """The campaigns are over: the same command starts a new one."""
        for run in self.runs:
            await self.redis.delete(run["key"])

    @staticmethod
    def checkIn(run: Run) -> dict:
        return run["context"]["checkins"][-1]

    def retryDue(self, run: Run) -> bool:
        policy = run["context"]["retry_policy"]
        waited = time.time() >= run["outcomeAt"] + policy["retry_gap_min"] * 60
        return self.checkIn(run)["status"] in MISSED and run["attempt"] < policy["retry_attempts"] and waited

    def claimable(self, run: Run) -> bool:
        return run["context"]["status"] == "active" and (self.checkIn(run)["status"] == "pending" or self.retryDue(run))

    def record(self, run: Run, kind: str, summary: str, data: dict | None = None) -> None:
        event = {"occurred_at": now().isoformat(), "kind": kind, "summary": summary, "data": data or {}}
        run["context"]["recent_events"].append(event)

    # ----- the changes: an answer, or None if it isn't allowed now -----

    def claim(self, run: Run, body: dict) -> dict | None:
        if not self.claimable(run):
            return None
        run["attempt"] += self.retryDue(run)
        run["leaseUntil"] = time.time() + body["lease_sec"]
        self.checkIn(run)["status"] = "claimed"
        self.say(f"Traveller: call {run['attempt'] + 1} of {run['context']['retry_policy']['retry_attempts'] + 1}")
        return {"attempt": run["attempt"]}

    def started(self, run: Run, body: dict) -> dict | None:
        if self.checkIn(run)["status"] not in ("claimed", "in_progress"):
            return None
        self.checkIn(run)["status"] = "in_progress"
        return {}

    def outcome(self, run: Run, body: dict) -> dict | None:
        status = body["status"]
        if self.checkIn(run)["status"] not in ("claimed", "in_progress") or body["attempt"] != run["attempt"]:
            return None
        self.checkIn(run)["status"], run["outcomeAt"] = status, time.time()
        if status == "confirmed_safe":
            run["context"]["last_confirmed_checkin_at"] = body["occurred_at"]
        self.record(run, EVENT_FOR.get(status, "checkin_missed"), f"Check-in call: {status}.")
        again = f" Next call in {run['context']['retry_policy']['retry_gap_min']} min."
        retrying = status in MISSED and run["context"]["status"] == "active"
        self.say(f"Traveller: {status.replace('_', ' ')}.{again if retrying else ''}")
        return {}

    def escalate(self, run: Run, body: dict) -> dict | None:
        if run["context"]["status"] not in ("active", "escalated"):
            return None
        run["context"]["status"] = "escalated"
        self.record(run, "escalated", f"Escalated: {body['reason']}.")
        self.say("Alerting the contact.")
        return {}

    def event(self, run: Run, body: dict) -> dict:
        self.record(run, body["kind"], body["summary"], body["data"])
        self.say(body["summary"])
        return {}

    # ----- how it went -----

    def settled(self) -> bool:
        """No more calls to a traveller. The contact's alert may still be running."""
        return all(
            run["context"]["status"] == "escalated" or self.checkIn(run)["status"] == "confirmed_safe"
            for run in self.runs
        )

    def result(self) -> str:
        return "; ".join(self.resultOf(run) for run in self.runs)

    def resultOf(self, run: Run) -> str:
        if run["context"]["status"] != "escalated":
            return "safe" if self.checkIn(run)["status"] == "confirmed_safe" else "unfinished"
        events = {
            event["kind"]: event.get("data", {}) for event in run["context"]["recent_events"]
        }  # the latest of each kind
        if "contact_not_reached" in events:
            return "THE CONTACT WAS NOT REACHED"
        reached = events.get("contact_called", {}).get("result", "unfinished")
        return f"contact alerted: {reached.replace('_', ' ')}"
