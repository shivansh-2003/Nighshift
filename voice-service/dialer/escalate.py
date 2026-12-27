"""Something is wrong: tell the trusted contact, by text and then by phone, whatever crashes in between."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from agent.facts import buildIncidentFacts
from agent.scripts import Scripts
from dialer.api import NightShiftApi, Refused
from dialer.place import Dialer
from dialer.store import ESCALATIONS, LONGEST_CALL_S, RECHECK_S, DialStore

OPEN = ("scheduled", "active", "escalated")
CALLS = 3
CALL_GAP_S = 120
# The contact hasn't heard the alert after these. Anything else is an answer, and ringing again would not change it.
NOT_REACHED = ("no_answer", "voicemail", "failed", "not_available", "hung_up_before_briefing")


def smsText(context: dict, reason: Any) -> str:
    """The same facts the call uses, so the text and the bot can't disagree."""
    lines = Scripts(buildIncidentFacts(context, reason=reason), datetime.now(UTC))
    facts = [lines.happened(), lines.journey(), lines.lastSafe(), "NightShift has not contacted the police."]
    return " ".join([f"NightShift safety alert about {lines.name}.", *facts])


@dataclass
class Escalation:
    """esc:{journeyId}:{reason} is owed until its step is "done". Each step is saved, so running again resumes.

    The reason is part of the name: an SOS after an alert about missed check-ins is news, and alerts again.
    """

    store: DialStore
    api: NightShiftApi
    dialer: Dialer

    async def sos(self, journeyId: str) -> None:
        """A press while the alert is running changes nothing. One after it is over is news: alert again."""
        key = f"esc:{journeyId}:sos"
        if await self.store.redis.hget(key, "step") == "done":
            following = int(await self.store.redis.hget(key, "calls") or 0) + 1  # a new call needs a new dial id
            await self.store.redis.persist(key)
            await self.store.redis.hdel(key, "sms_sid", "sms_at")  # before the step changes: a crash repeats both
            await self.store.redis.hset(key, mapping={"calls": following, "first": following, "step": "again"})
        await self.decide(journeyId, "sos")
        await self.notify(journeyId, "sos")

    async def decide(self, journeyId: str, reason: str) -> None:
        """From the first write on, the escalation is owed."""
        key = f"esc:{journeyId}:{reason}"
        if await self.store.redis.hget(key, "step") == "done":
            await self.store.redis.zrem(ESCALATIONS, key)
            return
        await self.store.redis.hsetnx(key, "opened_at", time.time())
        await self.store.checkAgain(ESCALATIONS, key, RECHECK_S)
        if await self.pointless(key, journeyId, await self.api.callContext(journeyId)):
            return
        try:
            await self.api.escalate(journeyId, "missed_checkins" if reason == "missed_checkins" else "sos")
        except Refused as error:  # escalated before for another reason, or not begun: the contact is told either way
            logger.info(f"[ESCALATE] {key}: {error}")

    async def pointless(self, key: str, journeyId: str, context: dict) -> bool:
        consent = context["escalation_contact"]["consent_status"]
        if context["status"] in OPEN and consent in (None, "accepted"):
            return False
        why = f"the contact's consent is {consent}" if context["status"] in OPEN else f"journey {context['status']}"
        await self.api.event(journeyId, key, "escalation_skipped", f"Stopped alerting the contact: {why}.")
        await self.close(key)
        return True

    async def notify(self, journeyId: str, reason: str) -> None:
        """The text, then the call. Only one worker at a time, or both would send the text."""
        key = f"esc:{journeyId}:{reason}"
        async with self.store.only(key) as mine:
            owed = await self.store.redis.hgetall(key)
            if not mine or owed.get("step") == "done":
                return
            context = await self.api.callContext(journeyId)
            if await self.pointless(key, journeyId, context):
                return
            contact = context["escalation_contact"]
            if "sms_sid" not in owed:
                sid = await self.dialer.text(contact["phone_e164"], smsText(context, reason))
                sent = {"sms_sid": sid or "", "sms_at": datetime.now(UTC).isoformat() if sid else ""}
                await self.store.redis.hset(key, mapping=sent)
                owed |= sent
            number = owed.get("calls", "0")
            placed = await self.dialer.place(
                f"ca:{journeyId}:{contact['id']}:{reason}:{number}",
                contact["phone_e164"],
                person=contact["id"],
                purpose="contact_alert",
                journey_id=journeyId,
                reason=reason,
                number=number,
                sms_at=owed["sms_at"],
            )
            # Once it rings, contactCalled() decides what is next. This is only for when that never comes.
            await self.store.checkAgain(ESCALATIONS, key, LONGEST_CALL_S if placed else RECHECK_S)
            if owed["sms_sid"]:
                summary, data = f"SMS sent to {contact['name']}.", {"provider_id": owed["sms_sid"]}
                await self.api.event(journeyId, owed["sms_sid"], "contact_sms_sent", summary, data)
            else:
                await self.api.event(
                    journeyId, f"{key}:{number}", "contact_sms_failed", f"No SMS could be sent to {contact['name']}."
                )

    async def contactCalled(self, dial: dict[str, str], result: str) -> None:
        """How a contact call went: finished, or another try. Safe to repeat for the same dial."""
        journeyId = dial["journey_id"]
        key, number = f"esc:{journeyId}:{dial['reason']}", int(dial["number"])
        owed = await self.store.redis.hgetall(key)
        if owed.get("step") == "done" or int(owed.get("calls", 0)) != number:
            return
        if result not in NOT_REACHED:
            await self.close(key)
        elif number + 1 - int(owed.get("first", 0)) < CALLS:
            await self.store.redis.hset(key, "calls", number + 1)
            await self.store.checkAgain(ESCALATIONS, key, CALL_GAP_S)
        else:
            summary = f"The contact could not be reached in {CALLS} calls."
            await self.api.event(journeyId, f"{key}:{number}", "contact_not_reached", summary)
            await self.close(key)

    async def close(self, key: str) -> None:
        await self.store.redis.hset(key, "step", "done")
        await self.store.drop(ESCALATIONS, key)

    async def resume(self, key: str) -> None:
        """For an escalation left open: decide() may itself have been cut short."""
        journeyId, reason = key.split(":")[1:]
        await self.decide(journeyId, reason)
        await self.notify(journeyId, reason)
