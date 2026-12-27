import uuid
from collections.abc import Sequence

from fastapi import APIRouter

from app.core.auth import CurrentUser
from app.core.db import DB
from app.domain import consent, contacts, journeys
from app.models import EmergencyContact, SmsMessage
from app.schemas import Contact, ContactIn, ContactUpdate, Invitation, Message

router = APIRouter(prefix="/contacts", tags=["contacts"])


async def out(db: DB, contact: EmergencyContact) -> Contact:
    waiting = await consent.open_invitation(db, contact.id)
    shown = Contact.model_validate(contact)
    return shown.model_copy(update={"invitation": Invitation.model_validate(waiting) if waiting else None})


@router.get("", response_model=list[Contact])
async def list_contacts(user: CurrentUser, db: DB) -> list[Contact]:
    return [await out(db, c) for c in await contacts.list_contacts(db, user.id)]


@router.post("", response_model=Contact, status_code=201)
async def create_contact(body: ContactIn, user: CurrentUser, db: DB) -> EmergencyContact:
    return await contacts.create_contact(db, user.id, body.model_dump())


@router.patch("/{contact_id}", response_model=Contact)
async def update_contact(contact_id: uuid.UUID, body: ContactUpdate, user: CurrentUser, db: DB) -> Contact:
    return await out(
        db, await consent.update_contact(db, user, contact_id, body.model_dump(exclude_unset=True))
    )


@router.post("/{contact_id}/invite", response_model=Contact)
async def invite(contact_id: uuid.UUID, user: CurrentUser, db: DB) -> Contact:
    return await out(db, await consent.invite(db, user, contact_id))


@router.post("/{contact_id}/remind", response_model=Contact)
async def remind(contact_id: uuid.UUID, user: CurrentUser, db: DB) -> Contact:
    return await out(db, await consent.remind(db, user, contact_id))


@router.get("/{contact_id}/messages", response_model=list[Message])
async def messages(contact_id: uuid.UUID, user: CurrentUser, db: DB) -> Sequence[SmsMessage]:
    return await consent.messages(db, user, contact_id)


@router.delete("/{contact_id}", status_code=204)
async def delete_contact(
    contact_id: uuid.UUID, user: CurrentUser, db: DB, reassign_to: uuid.UUID | None = None
) -> None:
    await journeys.remove_contact(db, user, contact_id, reassign_to)
