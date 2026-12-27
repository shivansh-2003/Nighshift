"""Emergency contacts: CRUD, eligibility and spoken-name resolution."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import Conflict, NotFound
from app.domain.validation import normalize_phone
from app.models import ConsentStatus, EmergencyContact

CONTACT_FIELDS = (
    "name",
    "phone_e164",
    "relationship",
    "aliases",
    "preferred_language",
    "priority",
    "traveller_permissions",
)
PERMISSIONS = ("calls", "journey", "location")  # a text isn't one: without it they are no contact
FUZZY_THRESHOLD = 0.85


def is_escalation_eligible(contact: EmergencyContact) -> bool:
    """Safety rule 3: only a contact who accepted. Until CONSENT_REQUIRED is on, also one never invited."""
    never_asked_is_fine = contact.consent_status is None and not settings.consent_required
    return contact.deleted_at is None and (
        contact.consent_status == ConsentStatus.accepted or never_asked_is_fine
    )


def why_not_eligible(contact: EmergencyContact) -> str:
    name = contact.name
    if contact.consent_status is None:
        return f"{name} hasn't been invited yet, so we can't alert {name} if something goes wrong. Choose another contact, or invite {name} first."
    if contact.consent_status == ConsentStatus.pending:
        return f"{name} hasn't accepted yet, so we can't alert {name} if something goes wrong. Choose another contact, or send {name} a reminder."
    return f"{name} can't be alerted if something goes wrong. Choose another contact."


def permissions(contact: EmergencyContact) -> dict[str, bool]:
    """What this contact may get in an alert: only what the traveller offers and the contact agreed to."""
    if not is_escalation_eligible(contact):
        return dict.fromkeys(PERMISSIONS, False)
    asked = contact.consent_status is not None
    return {
        p: bool(contact.traveller_permissions.get(p) and (contact.contact_permissions.get(p) or not asked))
        for p in PERMISSIONS
    }


async def list_contacts(db: AsyncSession, user_id: uuid.UUID) -> Sequence[EmergencyContact]:
    return (
        await db.scalars(
            select(EmergencyContact)
            .where(EmergencyContact.user_id == user_id, EmergencyContact.deleted_at.is_(None))
            .order_by(EmergencyContact.priority, EmergencyContact.name)
        )
    ).all()


async def get_contact(
    db: AsyncSession,
    user_id: uuid.UUID,
    contact_id: uuid.UUID,
    *,
    include_deleted: bool = False,
    lock: bool = False,
) -> EmergencyContact:
    # Lock a contact before its journeys, never after. key_share: a plain FOR UPDATE would block (and could
    # deadlock with) an SOS that is saving an alert for this contact.
    contact = await db.get(
        EmergencyContact, contact_id, with_for_update={"key_share": True} if lock else None
    )
    if not contact or contact.user_id != user_id or (contact.deleted_at and not include_deleted):
        raise NotFound("Contact not found.")
    return contact


async def _save(db: AsyncSession, contact: EmergencyContact) -> EmergencyContact:
    try:
        await db.flush()
    except IntegrityError as e:
        raise Conflict("You already have a contact with this phone number.", field="phone") from e
    return contact


async def create_contact(db: AsyncSession, user_id: uuid.UUID, values: dict) -> EmergencyContact:
    values["phone_e164"] = normalize_phone(values["phone_e164"])
    contact = EmergencyContact(user_id=user_id, **{k: v for k, v in values.items() if k in CONTACT_FIELDS})
    db.add(contact)
    return await _save(db, contact)


async def update_contact(
    db: AsyncSession, user_id: uuid.UUID, contact_id: uuid.UUID, patch: dict
) -> EmergencyContact:
    contact = await get_contact(db, user_id, contact_id)
    if "phone_e164" in patch:
        patch["phone_e164"] = normalize_phone(patch["phone_e164"])
    for field in CONTACT_FIELDS:
        if field in patch:
            setattr(contact, field, patch[field])
    return await _save(db, contact)


def soft_delete(contact: EmergencyContact) -> None:
    contact.deleted_at = datetime.now(UTC)


def resolve_contact(
    contacts: Sequence[EmergencyContact], ref: str
) -> tuple[EmergencyContact | None, list[EmergencyContact]]:
    """Match a spoken reference ("my sister", "Priya", "didi") to one contact.

    Returns (match, []) on a single confident match, otherwise (None, candidates): the ambiguous
    matches, or every contact when nothing matched, so the agent can list them.
    """
    words = ref.casefold().strip()
    for prefix in ("my ", "to my ", "call my "):
        words = words.removeprefix(prefix)

    def names(c: EmergencyContact) -> list[str]:
        full = c.name.casefold()
        return [full, full.split()[0], *(a.casefold() for a in c.aliases), (c.relationship or "").casefold()]

    exact = [c for c in contacts if words in names(c)]
    if len(exact) == 1:
        return exact[0], []
    if exact:
        return None, exact

    scored = sorted(
        ((max(SequenceMatcher(None, words, n).ratio() for n in names(c) if n), c) for c in contacts),
        key=lambda pair: pair[0],
        reverse=True,
    )
    confident = [c for score, c in scored if score >= FUZZY_THRESHOLD]
    if len(confident) == 1:
        return confident[0], []
    return None, confident or list(contacts)
