"""Telling the contact something is wrong, the page they open, and telling them when it is over."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import links
from app.core.errors import NotFound
from app.domain import sms
from app.domain.contacts import is_escalation_eligible, permissions
from app.domain.events import record
from app.models import (
    Actor,
    Alert,
    AlertKind,
    CheckIn,
    CheckInStatus,
    EmergencyContact,
    Journey,
    Provenance,
    SmsKind,
    SmsMessage,
    SmsStatus,
    User,
)

REPEAT = timedelta(minutes=10)  # the same alert again this soon is one alert
LINK_TTL = timedelta(hours=24)
TEXT_FOR = {
    AlertKind.missed_checkins: SmsKind.missed_checkins_alert,
    AlertKind.help: SmsKind.help_alert,
}


async def open_alert(db: AsyncSession, journey: Journey, kind: AlertKind) -> EmergencyContact | None:
    """Queue a text to the journey's contact, once. The caller holds the journey's lock, so two presses can't
    both open one. Returns the contact being alerted, or None if nobody may be."""
    contact = await db.get(EmergencyContact, journey.escalation_contact_id)
    if not contact or not is_escalation_eligible(contact):
        record(
            db,
            journey,
            "escalation_skipped",
            f"{contact.name if contact else 'The contact'} hasn't agreed to be alerted, so nobody was texted.",
            provenance=Provenance.system_generated,
            actor=Actor.system,
        )
        return None
    t = datetime.now(UTC)
    if await db.scalar(
        select(Alert.id).where(
            Alert.journey_id == journey.id,
            Alert.contact_id == contact.id,
            Alert.kind == kind,
            Alert.opened_at > t - REPEAT,
            # A text that never went out told nobody, so asking again must try again.
            ~exists().where(
                SmsMessage.alert_id == Alert.id,
                SmsMessage.status.in_((SmsStatus.failed, SmsStatus.cancelled)),
            ),
        )
    ):
        return contact
    alert = Alert(journey_id=journey.id, contact_id=contact.id, kind=kind, opened_at=t)
    db.add(alert)
    await db.flush()
    await sms.queue(
        db,
        TEXT_FOR[kind],
        contact.phone_e164,
        f"alert:{alert.id}",
        user_id=journey.user_id,
        contact_id=contact.id,
        journey_id=journey.id,
        alert_id=alert.id,
    )
    return contact


async def close(db: AsyncSession, journey: Journey) -> None:
    """The journey ended: close its alerts, and send each contact who was texted one closing text."""
    closed = (
        await db.scalars(
            update(Alert)
            .where(Alert.journey_id == journey.id, Alert.closed_at.is_(None))
            .values(closed_at=datetime.now(UTC))
            .returning(Alert)
        )
    ).all()
    newest = {a.contact_id: a for a in sorted(closed, key=lambda a: a.opened_at)}
    for alert in newest.values():
        texts = SmsMessage.journey_id == journey.id, SmsMessage.contact_id == alert.contact_id
        await db.execute(  # not tried yet, so they would only learn of it now that it is over
            update(SmsMessage)
            .where(*texts, SmsMessage.status == SmsStatus.queued, SmsMessage.attempts == 0)
            .values(status=SmsStatus.cancelled)
        )
        told = await db.scalar(
            select(SmsMessage.to_e164)
            .where(*texts, SmsMessage.alert_id.is_not(None), SmsMessage.status != SmsStatus.cancelled)
            .limit(1)
        )
        if told:
            await sms.queue(
                db,
                SmsKind.closing,
                told,
                f"closing:{alert.id}",
                user_id=journey.user_id,
                contact_id=alert.contact_id,
                journey_id=journey.id,
                alert_id=alert.id,
            )


async def current(db: AsyncSession, journey: Journey) -> tuple[Alert, SmsMessage] | None:
    """The newest open alert to the journey's contact, with its text."""
    row = (
        await db.execute(
            select(Alert, SmsMessage)
            .join(SmsMessage, (SmsMessage.alert_id == Alert.id) & (SmsMessage.kind != SmsKind.closing))
            .where(
                Alert.journey_id == journey.id,
                Alert.contact_id == journey.escalation_contact_id,
                Alert.closed_at.is_(None),
            )
            .order_by(Alert.opened_at.desc())
            .limit(1)
        )
    ).first()
    return (row[0], row[1]) if row else None


async def last_confirmed(db: AsyncSession, journey_id: uuid.UUID) -> datetime | None:
    return await db.scalar(
        select(CheckIn.outcome_at)
        .where(CheckIn.journey_id == journey_id, CheckIn.status == CheckInStatus.confirmed_safe)
        .order_by(CheckIn.outcome_at.desc().nulls_last())
        .limit(1)
    )


async def view(db: AsyncSession, token: str) -> dict:
    """The contact's page: only this alert, only while it lasts, and only what both sides agreed to."""
    alertId = links.read("alert", token)
    alert = await db.get(Alert, alertId) if alertId else None
    if not alert:
        raise NotFound("This link doesn't work any more.")
    journey = await db.get_one(Journey, alert.journey_id)
    contact = await db.get_one(EmergencyContact, alert.contact_id)
    user = await db.get_one(User, journey.user_id)
    if (
        alert.closed_at
        or alert.opened_at < datetime.now(UTC) - LINK_TTL
        or journey.escalation_contact_id != contact.id
        or not is_escalation_eligible(contact)
    ):
        return {"ended": True, "traveller_name": user.display_name}
    allowed = permissions(contact)
    shared = allowed["location"] and bool(journey.share_location)
    page = {
        "ended": False,
        "traveller_name": user.display_name,
        "traveller_phone": user.phone_e164,
        "timezone": user.timezone,
        "kind": alert.kind,
        "opened_at": alert.opened_at,
        "location_shared": shared,
    }
    if allowed["journey"]:
        page |= {
            "origin": journey.origin_label,
            "destination": journey.destination_label,
            "expected_arrival_at": journey.expected_arrival_at,
            "last_confirmed_at": await last_confirmed(db, journey.id),
        }
    if shared and journey.last_location:
        at = datetime.fromisoformat(journey.last_location["recorded_at"])
        page["location"] = {
            **journey.last_location,
            "age_sec": max(0, int((datetime.now(UTC) - at).total_seconds())),
        }
    return page
