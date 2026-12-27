"""Pages for contacts, who have no account: their link is the only key (app/core/links.py)."""

from fastapi import APIRouter

from app.core.db import DB
from app.domain import alerts, consent
from app.schemas import AcceptInvite, AlertPage, DeclineInvite, Invite, Link

router = APIRouter(tags=["public"])


@router.post("/invites/view", response_model=Invite)
async def view_invite(body: Link, db: DB) -> dict:
    """Changes nothing: opening a link is never a yes."""
    return await consent.view(db, body.token)


@router.post("/invites/code", status_code=204)
async def send_code(body: Link, db: DB) -> None:
    await consent.send_contact_code(db, body.token)


@router.post("/invites/accept", response_model=Invite)
async def accept(body: AcceptInvite, db: DB) -> dict:
    return await consent.accept(db, body.token, body.code, body.permissions.model_dump())


@router.post("/invites/decline", response_model=Invite)
async def decline(body: DeclineInvite, db: DB) -> dict:
    return await consent.decline(db, body.token, unknown=body.unknown_person)


@router.post("/invites/withdraw", response_model=Invite)
async def withdraw(body: Link, db: DB) -> dict:
    return await consent.withdraw(db, body.token)


@router.post("/alerts/view", response_model=AlertPage)
async def view_alert(body: Link, db: DB) -> dict:
    return await alerts.view(db, body.token)
