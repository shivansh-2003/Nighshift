import uuid
from collections.abc import Sequence

from fastapi import APIRouter

from app.core.auth import CurrentUser
from app.core.db import DB
from app.domain import contacts, journeys
from app.models import EmergencyContact
from app.schemas import Contact, ContactIn, ContactUpdate

router = APIRouter(prefix="/contacts", tags=["contacts"])


@router.get("", response_model=list[Contact])
async def list_contacts(user: CurrentUser, db: DB) -> Sequence[EmergencyContact]:
    return await contacts.list_contacts(db, user.id)


@router.post("", response_model=Contact, status_code=201)
async def create_contact(body: ContactIn, user: CurrentUser, db: DB) -> EmergencyContact:
    return await contacts.create_contact(db, user.id, body.model_dump())


@router.patch("/{contact_id}", response_model=Contact)
async def update_contact(
    contact_id: uuid.UUID, body: ContactUpdate, user: CurrentUser, db: DB
) -> EmergencyContact:
    return await contacts.update_contact(db, user.id, contact_id, body.model_dump(exclude_unset=True))


@router.delete("/{contact_id}", status_code=204)
async def delete_contact(
    contact_id: uuid.UUID, user: CurrentUser, db: DB, reassign_to: uuid.UUID | None = None
) -> None:
    await journeys.remove_contact(db, user, contact_id, reassign_to)
