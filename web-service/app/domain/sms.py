"""Texts: queued in the transaction that causes them, worded when they are sent, then followed to delivery."""

import re
import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import links
from app.domain import location
from app.domain.contacts import is_escalation_eligible, permissions
from app.domain.events import local_time, record
from app.models import (
    Actor,
    Alert,
    AlertKind,
    CheckIn,
    CheckInStatus,
    ContactInvitation,
    EmergencyContact,
    InvitationStatus,
    Journey,
    JourneyStatus,
    Provenance,
    SmsCode,
    SmsKind,
    SmsMessage,
    SmsStatus,
    User,
)

K, Status = SmsKind, SmsStatus
FINISHED = (JourneyStatus.completed, JourneyStatus.cancelled)
UNANSWERED = (CheckInStatus.no_answer, CheckInStatus.unreachable)
MISSED = (*UNANSWERED, CheckInStatus.failed, CheckInStatus.uncertain)
ON_TIMELINE = {K.missed_checkins_alert: "alert", K.help_alert: "SOS", K.closing: "closing"}
HOW_IT_WENT = {
    Status.sent: "was sent",
    Status.delivered: "was delivered",
    Status.failed: "could not be delivered",
}
# A result may only move a text forward. The last three are final.
RANK = {
    Status.queued: 0,
    Status.sending: 1,
    Status.sent: 2,
    Status.delivered: 3,
    Status.failed: 3,
    Status.cancelled: 3,
}


def plain(words: str | None, limit: int = 40) -> str:
    """People choose their own names, and we text them to others: nothing in one may turn into a link."""
    return " ".join(re.sub(r"[./:@#\\]+", " ", words or "").split())[:limit]


def first(name: str) -> str:
    return (plain(name).split() or ["they"])[0]


async def queue(
    db: AsyncSession, kind: SmsKind, to: str, dedupeKey: str, *, user_id: uuid.UUID, **ids: uuid.UUID | None
) -> None:
    """At most one text per dedupeKey, however often this runs."""
    await db.execute(
        insert(SmsMessage)
        .values(
            kind=kind,
            to_e164=to,
            dedupe_key=dedupeKey,
            next_attempt_at=datetime.now(UTC),
            user_id=user_id,
            **ids,
        )
        .on_conflict_do_nothing()
    )


async def render(db: AsyncSession, m: SmsMessage) -> str | None:
    """The words, from what is true now. None: it shouldn't be sent any more."""
    if m.kind in (K.traveller_code, K.contact_code):
        code = await db.get(SmsCode, m.code_id)
        if not code or code.used_at or code.expires_at <= datetime.now(UTC):
            return None
        return f"{links.code(code.id)} is your NightShift code. It works for 10 minutes. Don't share it with anyone."
    contact = await db.get(EmergencyContact, m.contact_id) if m.contact_id else None
    user = await db.get(User, m.user_id)
    if not contact or not user:
        return None
    traveller, name = plain(user.display_name), first(contact.name)
    if m.kind == K.contact_unavailable:
        trip = await db.get(Journey, m.journey_id) if m.journey_id else None
        if not trip or trip.status in FINISHED:
            return None
        return (
            f"NightShift: {name} can no longer be alerted for your journey to "
            f"{plain(trip.destination_label)}. Choose another contact in NightShift. Your check-in calls continue."
        )

    if contact.deleted_at or contact.phone_e164 != m.to_e164:
        return None  # removed, or it is someone else's number now
    if m.kind in (K.invitation, K.invitation_reminder):
        invitation = await db.get(ContactInvitation, m.invitation_id)
        if not invitation or invitation.status != InvitationStatus.open:
            return None
        start = "Reminder: " if m.kind == K.invitation_reminder else ""
        until = (
            "The link works for 7 days."
            if m.kind == K.invitation
            else f"The link works until {invitation.expires_at.astimezone(ZoneInfo(user.timezone)):%-d %B}."
        )
        return (
            f"{start}{traveller} has asked you to be their emergency contact on NightShift, a travel safety "
            f"service. See what this means and choose yes or no: {links.url('invite', invitation.id)} {until}"
        )
    if not is_escalation_eligible(contact):
        return None
    if m.kind == K.welcome and m.invitation_id:
        return (
            f"You're now an emergency contact for {traveller}. We'll only message you if {first(user.display_name)} "
            f"misses check-ins or asks for help. Change your mind any time: {links.url('invite', m.invitation_id)}"
        )
    alert = await db.get(Alert, m.alert_id) if m.alert_id else None
    journey = await db.get(Journey, m.journey_id) if m.journey_id else None
    if not alert or not journey:
        return None
    if m.kind == K.closing:
        return closing_words(alert, journey, user, contact)
    if alert.closed_at:
        return None
    return await alert_words(db, alert, journey, user, contact)


def closing_words(alert: Alert, journey: Journey, user: User, contact: EmergencyContact) -> str:
    """What the traveller said, not that we know they are safe."""
    name, at = first(user.display_name), local_time(alert.closed_at or datetime.now(UTC), user.timezone)
    what = (
        f"{name} told us at {at} that they are safe."
        if journey.status == JourneyStatus.completed
        else f"{name} ended the journey at {at}."
    )
    ended = " Location sharing for this alert has ended."
    shared = permissions(contact)["location"] and journey.share_location
    return f"Update from NightShift: {what} You may still want to call {name}.{ended if shared else ''}"


async def alert_words(
    db: AsyncSession, alert: Alert, journey: Journey, user: User, contact: EmergencyContact
) -> str:
    """Each fact with its time, what isn't known said plainly, and no promise that help is coming."""
    name, tz, allowed = first(user.display_name), user.timezone, permissions(contact)
    checkins = (await db.scalars(select(CheckIn).where(CheckIn.journey_id == journey.id))).all()
    safeAt = max(
        (c.outcome_at for c in checkins if c.status == CheckInStatus.confirmed_safe and c.outcome_at),
        default=None,
    )
    if alert.kind == AlertKind.help:
        said = [f"URGENT NightShift alert. {name} asked for help at {local_time(alert.opened_at, tz)}."]
    else:
        missed = [c for c in checkins if c.status in MISSED and (not safeAt or c.due_at > safeAt)]
        since = local_time(min((c.due_at for c in missed), default=alert.opened_at), tz)
        rangOut = all(c.status in UNANSWERED for c in missed)
        verb = "hasn't answered" if rangOut else "hasn't confirmed being safe on"
        said = [
            f"NightShift alert about {name}. {name} {verb} our check-in calls since {since}.",
            f"This doesn't prove {name} is in danger.",
        ]
    if allowed["journey"]:
        said.append(f"Travelling from {plain(journey.origin_label)} to {plain(journey.destination_label)}")
        said[-1] += (
            f", expected {local_time(journey.expected_arrival_at, tz)}."
            if journey.expected_arrival_at
            else "."
        )
        said.append(
            f"Last confirmed safe: {local_time(safeAt, tz)}."
            if safeAt
            else "Not confirmed safe on this journey yet."
        )
    link = links.url("alert", alert.id)
    if allowed["location"] and journey.share_location:
        place = await location.named(journey)
        said.append(location.words(place, name, tz, datetime.now(UTC)))
        said.append(f"{'Map' if place else 'Details'}: {link}")
    else:
        said.append(f"Location isn't shared for this journey. Details: {link}")
    said.append(
        f"Call {name} now. If you think there is danger, call 112."
        if alert.kind == AlertKind.help
        else f"Please try calling {name}."
    )
    return " ".join([*said, "We have not contacted the police."])


async def advance(db: AsyncSession, m: SmsMessage, status: SmsStatus, error: str | None = None) -> None:
    """Move a locked row forward. Late and repeated results change nothing."""
    if RANK[status] <= RANK[m.status]:
        return
    m.status, m.error_code = status, error
    if status in (Status.sent, Status.delivered) and not m.sent_at:
        m.sent_at = datetime.now(UTC)
    if m.kind in ON_TIMELINE and status in HOW_IT_WENT and m.journey_id:
        journey = await db.get_one(Journey, m.journey_id)
        contact = await db.get_one(EmergencyContact, m.contact_id)
        record(
            db,
            journey,
            f"contact_sms_{status}",
            f"The {ON_TIMELINE[SmsKind(m.kind)]} text to {contact.name} {HOW_IT_WENT[status]}.",
            provenance=Provenance.system_generated,
            actor=Actor.system,
            data={"kind": m.kind, **({"error_code": error} if error else {})},
        )
