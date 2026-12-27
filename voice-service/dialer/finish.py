"""How a dial ends. One place reports the result, whoever notices the end first."""

from __future__ import annotations

import time
from dataclasses import dataclass

from dialer.api import NightShiftApi, Refused
from dialer.checkins import CheckIns
from dialer.escalate import Escalation
from dialer.line import ENDED
from dialer.place import Dialer
from dialer.results import checkInOutcome, contactResult
from dialer.store import DialStore

AGENT_WAIT_S = 20  # the agent allows itself 8 s after the call to work out its result


@dataclass
class Finaliser:
    store: DialStore
    api: NightShiftApi
    dialer: Dialer
    checkIns: CheckIns
    escalation: Escalation

    async def finish(self, dialId: str) -> None:
        """Called when Twilio says the call ended, when the conversation ended, and by the reconciler.

        Safe to repeat. It waits for nothing: if the agent's result is still due, a later caller finishes.
        """
        async with self.store.only(f"finish:{dialId}") as mine:
            dial = await self.store.get(dialId)
            if not mine or dial.get("state") != "ended":
                return
            agentIsWriting = dial.get("streamed") and not dial.get("agent_result")
            if agentIsWriting and time.time() < float(dial["ended_at"]) + AGENT_WAIT_S:
                return
            if dial["purpose"] == "checkin":
                await self.checkIns.report(dialId, dial, checkInOutcome(dial))
            else:
                await self.contact(dialId, dial, contactResult(dial))
            await self.store.close(dialId)

    async def contact(self, dialId: str, dial: dict[str, str], result: str) -> None:
        summary = f"Alert call to the contact: {result.replace('_', ' ')}."
        try:
            key = dial.get("call_sid") or dialId
            await self.api.event(dial["journey_id"], key, "contact_called", summary, {"result": result})
        except Refused:
            pass  # the agent's own, fuller version is already stored under this key
        await self.escalation.contactCalled(dial, result)

    async def reconcile(self, key: str) -> None:
        """Catch up on a dial whose worker crashed or whose callback was lost: Twilio knows how it went."""
        dialId = key.removeprefix("dial:")
        dial = await self.store.get(dialId)
        if dial.get("state") in ("ended", "written"):
            await (self.finish(dialId) if dial["state"] == "ended" else self.store.close(dialId))
            return
        callSid = dial.get("call_sid")
        if dial and not callSid:
            person = "traveller" if dial["purpose"] == "checkin" else "escalation_contact"
            context = await self.api.callContext(dial["journey_id"])
            callSid = await self.dialer.recover(dialId, context[person]["phone_e164"])
        if not callSid:  # it never rang. The sweeper or the escalation places it again
            await self.store.close(dialId, forget=True)
            return
        if dial["purpose"] == "checkin":
            await self.checkIns.markStarted(dialId, callSid)
        call = await self.dialer.look(callSid)
        if call.status in ENDED:
            known = {"answered_by": call.answered_by} if call.answered_by else {}
            await self.store.advance(dialId, "ended", twilio_status=call.status, **known)
            await self.finish(dialId)
