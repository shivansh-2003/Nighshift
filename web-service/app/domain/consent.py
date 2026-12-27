"""Proving who owns a phone number, and a contact's agreement to be alerted."""

import hmac
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import phonenumbers
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import links
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.errors import Conflict, Invalid, NotFound, TooManyRequests
from app.domain import contacts, sms
from app.domain.events import record, touch
from app.domain.journeys import OPEN
from app.models import (
    Actor,
    CodePurpose,
    ConsentStatus,
    ContactInvitation,
    EmergencyContact,
    InvitationStatus,
    Journey,
    JourneyStatus,
    Provenance,
    SmsCode,
    SmsKind,
    SmsMessage,
    User,
)

C, Inv = ConsentStatus, InvitationStatus
TERMS_VERSION = 1  # raise it when contacts are asked for more than the invitation page says today
INVITE_TTL = timedelta(days=7)
INVITES_PER_DAY = 5  # by one traveller
INVITES_PER_NUMBER = 3  # a day, from anyone
MAX_DECLINES = 2

CODE_TTL = timedelta(minutes=10)
CODE_ATTEMPTS = 5
CODES_PER_HOUR = 3
# ponytail: one lock for everyone while a limit is counted, so two requests can't both take the last place.
# Lock per number if invitations are ever frequent enough to queue.
LIMIT_LOCK = 0x4E534C  # "NSL"


def now() -> datetime:
    return datetime.now(UTC)


def check_country(phone: str) -> None:
    allowed = {c.strip() for c in settings.sms_countries.split(",")}
    if phonenumbers.region_code_for_number(phonenumbers.parse(phone)) not in allowed:
        raise Invalid("NightShift can't text numbers in that country yet.", field="phone")


# --- codes ---


async def _send_code(
    db: AsyncSession,
    purpose: CodePurpose,
    subjectId: uuid.UUID,
    phone: str,
    *,
    user_id: uuid.UUID,
    **ids: uuid.UUID,
) -> None:
    check_country(phone)
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LIMIT_LOCK})
    recent = await db.scalar(
        select(func.count())
        .select_from(SmsCode)
        .where(
            or_(SmsCode.phone_e164 == phone, SmsCode.subject_id == subjectId),
            SmsCode.created_at > now() - timedelta(hours=1),
        )
    )
    if (recent or 0) >= CODES_PER_HOUR:
        raise TooManyRequests("Too many codes were sent. Try again in an hour.")
    code = SmsCode(purpose=purpose, subject_id=subjectId, phone_e164=phone, expires_at=now() + CODE_TTL)
    db.add(code)
    await db.flush()
    kind = SmsKind.traveller_code if purpose == CodePurpose.traveller_phone else SmsKind.contact_code
    await sms.queue(db, kind, phone, f"code:{code.id}", user_id=user_id, code_id=code.id, **ids)


async def _use_code(
    db: AsyncSession, purpose: CodePurpose, subjectId: uuid.UUID, phone: str, given: str
) -> None:
    """Only the newest code counts. Every try is saved in its own transaction, because a wrong one fails the
    request and would roll its own count back."""
    code = await db.scalar(
        select(SmsCode)
        .where(SmsCode.purpose == purpose, SmsCode.subject_id == subjectId, SmsCode.phone_e164 == phone)
        .order_by(SmsCode.created_at.desc())
        .limit(1)
    )
    if code:
        async with SessionLocal() as other, other.begin():
            counted = await other.scalar(
                update(SmsCode)
                .where(
                    SmsCode.id == code.id,
                    SmsCode.used_at.is_(None),
                    SmsCode.expires_at > now(),
                    SmsCode.attempts < CODE_ATTEMPTS,
                )
                .values(attempts=SmsCode.attempts + 1)
                .returning(SmsCode.id)
            )
        if counted and hmac.compare_digest(links.code(code.id), given):
            code.used_at = now()
            return
    raise Invalid("That code isn't right or has expired. Check it, or ask for a new one.", field="code")


# --- the traveller's own number ---


async def send_phone_code(db: AsyncSession, user: User) -> None:
    if not user.phone_e164:
        raise Invalid("Add your phone number first.", field="phone")
    await _send_code(db, CodePurpose.traveller_phone, user.id, user.phone_e164, user_id=user.id)


async def verify_phone(db: AsyncSession, user: User, code: str) -> User:
    await _use_code(db, CodePurpose.traveller_phone, user.id, user.phone_e164 or "", code)
    user.phone_verified_at = now()
    await db.flush()
    return user


# --- the traveller asks ---


async def _changed(db: AsyncSession, contact: EmergencyContact, summary: str) -> list[Journey]:
    """Log a consent or permission change on the journeys that rely on this contact, and have the voice
    service read them again."""
    journeys = (
        await db.scalars(
            select(Journey)
            .where(Journey.escalation_contact_id == contact.id, Journey.status.in_(OPEN))
            .order_by(Journey.status == JourneyStatus.scheduled)  # the one under way first
            .with_for_update()
        )
    ).all()
    for journey in journeys:
        touch(db, journey)
        record(
            db,
            journey,
            "contact_consent_changed",
            summary,
            provenance=Provenance.system_generated,
            actor=Actor.system,
            data={"consent_status": contact.consent_status},
        )
    await db.flush()
    return list(journeys)


async def _set(
    db: AsyncSession, contact: EmergencyContact, status: ConsentStatus, summary: str
) -> list[Journey]:
    contact.consent_status, contact.consent_updated_at = status, now()
    return await _changed(db, contact, f"{contact.name} {summary}")


async def open_invitation(db: AsyncSession, contact_id: uuid.UUID) -> ContactInvitation | None:
    return await db.scalar(
        select(ContactInvitation).where(
            ContactInvitation.contact_id == contact_id,
            ContactInvitation.status == Inv.open,
            ContactInvitation.expires_at > now(),
        )
    )


async def _end_links(db: AsyncSession, contact: EmergencyContact) -> None:
    await db.execute(
        update(ContactInvitation)
        .where(
            ContactInvitation.contact_id == contact.id, ContactInvitation.status.in_((Inv.open, Inv.accepted))
        )
        .values(status=Inv.superseded)
    )


async def _check_limits(db: AsyncSession, user: User, contact: EmergencyContact) -> None:
    name, phone = contact.name, contact.phone_e164
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LIMIT_LOCK})
    mine = ContactInvitation.user_id == user.id
    refusals = (
        await db.scalars(
            select(ContactInvitation.status).where(
                mine,
                ContactInvitation.phone_e164 == phone,
                ContactInvitation.status.in_((Inv.declined, Inv.unknown_person)),
            )
        )
    ).all()
    if Inv.unknown_person in refusals:
        raise Conflict("The person at this number said they don't know you. Check the number.")
    if len(refusals) >= MAX_DECLINES:
        raise Conflict(f"{name} said no twice, so NightShift won't ask again. Choose someone else.")

    async def today(who) -> int:
        count = select(func.count()).select_from(ContactInvitation)
        return (
            await db.scalar(count.where(who, ContactInvitation.created_at > now() - timedelta(days=1))) or 0
        )

    if await today(mine) >= INVITES_PER_DAY:
        raise TooManyRequests(f"You can send {INVITES_PER_DAY} invitations a day. Try again tomorrow.")
    if await today(ContactInvitation.phone_e164 == phone) >= INVITES_PER_NUMBER:
        raise TooManyRequests("This number was sent several invitations today. Try again tomorrow.")


async def invite(db: AsyncSession, user: User, contact_id: uuid.UUID) -> EmergencyContact:
    contact = await contacts.get_contact(db, user.id, contact_id, lock=True)
    if not user.phone_e164 or not user.phone_verified_at:
        raise Conflict("Verify your own phone number first: the invitation is sent in your name.")
    if contact.consent_status == C.accepted:
        raise Conflict(f"{contact.name} has already accepted.")
    if await open_invitation(db, contact.id):
        raise Conflict(f"{contact.name} has been invited already. You can send one reminder.")
    check_country(contact.phone_e164)
    await _check_limits(db, user, contact)
    await _end_links(db, contact)
    invitation = ContactInvitation(
        contact_id=contact.id,
        user_id=user.id,
        phone_e164=contact.phone_e164,
        terms_version=TERMS_VERSION,
        expires_at=now() + INVITE_TTL,
    )
    db.add(invitation)
    await db.flush()
    await _set(db, contact, C.pending, "was invited and can't be alerted until they accept.")
    await _text_contact(db, SmsKind.invitation, contact, invitation)
    return contact


async def remind(db: AsyncSession, user: User, contact_id: uuid.UUID) -> EmergencyContact:
    contact = await contacts.get_contact(db, user.id, contact_id, lock=True)
    invitation = await open_invitation(db, contact.id)
    if not invitation:
        raise Conflict(f"{contact.name} has no invitation waiting for an answer.")
    if invitation.reminded_at:
        raise Conflict(f"You already sent {contact.name} a reminder.")
    invitation.reminded_at = now()
    await _text_contact(db, SmsKind.invitation_reminder, contact, invitation)
    return contact


async def _text_contact(
    db: AsyncSession, kind: SmsKind, contact: EmergencyContact, invitation: ContactInvitation
) -> None:
    await sms.queue(
        db,
        kind,
        invitation.phone_e164,
        f"{kind}:{invitation.id}",
        user_id=invitation.user_id,
        contact_id=contact.id,
        invitation_id=invitation.id,
    )


async def update_contact(
    db: AsyncSession, user: User, contact_id: uuid.UUID, patch: dict
) -> EmergencyContact:
    contact = await contacts.get_contact(db, user.id, contact_id, lock=True)
    phone, offered = contact.phone_e164, contact.traveller_permissions
    if patch.get("traveller_permissions", offered) is None:
        del patch["traveller_permissions"]
    await contacts.update_contact(db, user.id, contact_id, patch)
    if contact.phone_e164 != phone:  # whoever answers there never agreed
        await _end_links(db, contact)
        if contact.consent_status in (C.accepted, C.pending):
            await _set(db, contact, C.suspended, "has a new number and must be invited again.")
    elif contact.traveller_permissions != offered:
        await _changed(db, contact, f"What {contact.name} may receive in an alert was changed.")
    return contact


async def messages(db: AsyncSession, user: User, contact_id: uuid.UUID) -> Sequence[SmsMessage]:
    contact = await contacts.get_contact(db, user.id, contact_id)
    return (
        await db.scalars(
            select(SmsMessage)
            .where(SmsMessage.contact_id == contact.id, SmsMessage.to_e164 != (user.phone_e164 or ""))
            .order_by(SmsMessage.created_at.desc())
        )
    ).all()


# --- the contact answers ---


async def _by_link(
    db: AsyncSession, token: str, *, lock: bool = False
) -> tuple[ContactInvitation, EmergencyContact]:
    gone = "This link doesn't work any more."
    invitationId = links.read("invite", token)
    invitation = await db.get(ContactInvitation, invitationId) if invitationId else None
    if not invitation:
        raise NotFound(gone)
    contact = await contacts.get_contact(
        db, invitation.user_id, invitation.contact_id, include_deleted=True, lock=lock
    )
    if lock:
        await db.refresh(invitation)  # it may have been answered while we waited for the lock
    if contact.deleted_at or invitation.status == Inv.superseded:
        raise NotFound(gone)
    return invitation, contact


async def _view(db: AsyncSession, invitation: ContactInvitation, contact: EmergencyContact) -> dict:
    user = await db.get_one(User, invitation.user_id)
    state: str = invitation.status
    if invitation.status == Inv.open and invitation.expires_at <= now():
        state = "expired"
    elif invitation.status == Inv.accepted and contact.consent_status != C.accepted:
        state = "ended"
    elif invitation.status == Inv.unknown_person:
        state = "declined"
    return {
        "state": state,
        "traveller_name": user.display_name,
        "traveller_phone_last4": user.phone_e164[-4:] if user.phone_e164 else None,
        "contact_name": contact.name,
        "terms_version": invitation.terms_version,
        "expires_at": invitation.expires_at,
        "offered": contact.traveller_permissions,
        "agreed": contact.contact_permissions if state == "accepted" else None,
    }


def _still_open(invitation: ContactInvitation) -> None:
    if invitation.status != Inv.open or invitation.expires_at <= now():
        raise Conflict("This invitation is no longer open. Ask for a new one if you still want to help.")


async def view(db: AsyncSession, token: str) -> dict:
    return await _view(db, *await _by_link(db, token))


async def send_contact_code(db: AsyncSession, token: str) -> None:
    invitation, contact = await _by_link(db, token)
    _still_open(invitation)
    await _send_code(
        db,
        CodePurpose.contact_accept,
        invitation.id,
        invitation.phone_e164,
        user_id=invitation.user_id,
        contact_id=contact.id,
        invitation_id=invitation.id,
    )


async def accept(db: AsyncSession, token: str, code: str, permissions: dict) -> dict:
    invitation, contact = await _by_link(db, token, lock=True)
    if invitation.status != Inv.accepted:
        _still_open(invitation)
        await _use_code(db, CodePurpose.contact_accept, invitation.id, invitation.phone_e164, code)
        invitation.status, invitation.responded_at = Inv.accepted, now()
        contact.contact_permissions = permissions
        await _set(db, contact, C.accepted, "accepted and can be alerted.")
        await _text_contact(db, SmsKind.welcome, contact, invitation)
    return await _view(db, invitation, contact)


async def decline(db: AsyncSession, token: str, *, unknown: bool) -> dict:
    invitation, contact = await _by_link(db, token, lock=True)
    if invitation.status not in (Inv.declined, Inv.unknown_person):
        _still_open(invitation)
        invitation.status = Inv.unknown_person if unknown else Inv.declined
        invitation.responded_at = now()
        await _set(db, contact, C.declined, "said no to being your emergency contact.")
    return await _view(db, invitation, contact)


async def withdraw(db: AsyncSession, token: str) -> dict:
    invitation, contact = await _by_link(db, token, lock=True)
    if invitation.status != Inv.accepted:
        raise Conflict("You aren't an emergency contact through this link, so there is nothing to stop.")
    if contact.consent_status == C.accepted:
        journeys = await _set(db, contact, C.revoked, "can no longer be alerted.")
        user = await db.get_one(User, invitation.user_id)
        if journeys and user.phone_e164 and user.phone_verified_at:
            await sms.queue(
                db,
                SmsKind.contact_unavailable,
                user.phone_e164,
                f"{SmsKind.contact_unavailable}:{invitation.id}",
                user_id=user.id,
                contact_id=contact.id,
                journey_id=journeys[0].id,
            )
    return await _view(db, invitation, contact)


async def expire(db: AsyncSession) -> None:
    """Worker tick: invitations nobody answered in time."""
    ended = (
        await db.execute(
            select(ContactInvitation, EmergencyContact)
            .join(EmergencyContact, EmergencyContact.id == ContactInvitation.contact_id)
            .where(ContactInvitation.status == Inv.open, ContactInvitation.expires_at <= now())
            .with_for_update(of=EmergencyContact, key_share=True, skip_locked=True)
        )
    ).all()
    for invitation, contact in ended:
        invitation.status = Inv.expired
        if contact.consent_status == C.pending and not contact.deleted_at:
            await _set(db, contact, C.expired, "didn't answer the invitation in time.")
