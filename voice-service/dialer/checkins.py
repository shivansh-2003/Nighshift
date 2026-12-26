"""Check-in calls: from "due" to the outcome the web app stores."""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from loguru import logger

from agent.facts import MISSED
from dialer.api import NightShiftApi, Refused
from dialer.escalate import Escalation
from dialer.place import Dialer
from dialer.store import DialStore


def statusOf(context: Mapping, checkInId: str) -> str | None:
    return next((c["status"] for c in context["checkins"] if c["id"] == checkInId), None)


def lastTry(context: Mapping, dial: Mapping[str, str]) -> bool:
    """No calls left, or the next one would start after the time limit. The web app sends no limit yet: then none."""
    policy = context["retry_policy"]
    if int(dial["attempt"]) >= (policy["retry_attempts"] or 0):
        return True
    dueAt = next((c["due_at"] for c in context["checkins"] if c["id"] == dial["check_in_id"]), None)
    if not policy.get("time_limit_min") or not dueAt:
        return False
    nextCall = max(time.time(), float(dial["ended_at"]) + (policy["retry_gap_min"] or 0) * 60)
    return nextCall > datetime.fromisoformat(dueAt).timestamp() + policy["time_limit_min"] * 60


@dataclass
class CheckIns:
    api: NightShiftApi
    store: DialStore
    dialer: Dialer
    escalation: Escalation
    workerId: str

    async def call(self, checkInId: str, journeyId: str) -> None:
        """For a checkin.due event and for a row the sweeper found. The claim lets only one of them through."""
        try:
            claimed = await self.api.claim(checkInId, self.workerId)
        except Refused:
            return
        context = await self.api.callContext(journeyId)
        if context["status"] != "active" or statusOf(context, checkInId) != "claimed":
            return
        attempt = str(claimed["attempt"])  # the server decides it, not the event
        dialId = f"ci:{checkInId}:{attempt}"
        fields = {"purpose": "checkin", "journey_id": journeyId, "check_in_id": checkInId, "attempt": attempt}
        phone = context["traveller"]["phone_e164"]
        if not phone:
            await self.report(dialId, {**fields, "ended_at": str(time.time())}, "unreachable")
        elif callSid := await self.dialer.place(dialId, phone, person=journeyId, **fields):
            await self.markStarted(dialId, callSid)

    async def sweep(self) -> None:
        """What the stream missed, such as a claim whose worker died."""
        for row in await self.api.due():
            await self.call(row["id"], row["journey_id"])

    async def markStarted(self, dialId: str, callSid: str) -> None:
        """Tell the web app the phone is ringing. Repeated by the reconciler until it was accepted."""
        dial = await self.store.get(dialId)
        if dial.get("started"):
            return
        try:
            try:
                await self.api.started(dial["check_in_id"], callSid)
            except Refused:
                await self.reclaim(dial)
                await self.api.started(dial["check_in_id"], callSid)
        except Refused as error:
            logger.warning(f"[DIAL] {dialId} is no longer wanted: {error}")
            if not dial.get("streamed"):  # they are not talking to us yet
                await self.dialer.hangUp(callSid)
            return
        await self.store.note(dialId, started="1")

    async def reclaim(self, dial: Mapping[str, str]) -> dict:
        """If our lease ran out, the web app set the check-in back to pending and takes nothing for it until claimed."""
        context = await self.api.callContext(dial["journey_id"])
        if statusOf(context, dial["check_in_id"]) == "pending":
            try:
                await self.api.claim(dial["check_in_id"], self.workerId)
            except Refused:
                pass  # someone else was faster, or the journey is over
        return context

    async def report(self, dialId: str, dial: Mapping[str, str], outcome: str) -> None:
        """Escalate, then record, then tell the contact: a crash after the record alone would tell nobody."""
        journeyId, attempt = dial["journey_id"], int(dial["attempt"])
        context = await self.reclaim(dial)
        reason = None
        if outcome == "help_requested":
            reason = "help_requested"
        elif outcome in MISSED and lastTry(context, dial):
            reason = "missed_checkins"
        if reason:
            await self.escalation.decide(journeyId, reason)
        try:
            await self.api.outcome(
                dial["check_in_id"],
                dial.get("call_sid") or dialId,
                status=outcome,
                attempt=attempt,
                call_sid=dial.get("call_sid"),
                detail={k: dial[k] for k in ("twilio_status", "answered_by", "sip_code", "error") if dial.get(k)},
                occurred_at=datetime.fromtimestamp(float(dial["ended_at"]), UTC).isoformat(),
            )
        except Refused as error:  # recorded before, or the check-in was replaced
            logger.info(f"[DIAL] {dialId}: outcome {outcome} not taken: {error}")
        if reason:
            await self.escalation.notify(journeyId, reason)
