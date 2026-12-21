"""Users, profile and journey defaults."""

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.domain.contacts import get_contact
from app.domain.validation import normalize_phone, validate_timezone
from app.models import JourneyDefaults, User


async def create_user(
    db: AsyncSession, *, email: str, password_hash: str, display_name: str, timezone: str | None
) -> User:
    user = User(
        email=email.strip().lower(),
        password_hash=password_hash,
        display_name=display_name.strip(),
        timezone=validate_timezone(timezone) if timezone else "UTC",
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as e:
        raise Conflict("An account with this email already exists.") from e
    db.add(JourneyDefaults(user_id=user.id))
    await db.flush()
    return user


PROFILE_FIELDS = (
    "display_name",
    "phone_e164",
    "timezone",
    "preferred_language",
    "location_sharing_default",
    "notification_channels",
    "escalation_preference",
)


async def update_profile(db: AsyncSession, user: User, patch: dict) -> User:
    if patch.get("phone_e164"):
        normalized = normalize_phone(patch["phone_e164"])
        if normalized != user.phone_e164:
            user.phone_verified_at = None
        patch["phone_e164"] = normalized
    if "timezone" in patch:
        validate_timezone(patch["timezone"])
    for field in PROFILE_FIELDS:
        if field in patch:
            setattr(user, field, patch[field])
    await db.flush()
    return user


async def get_defaults(db: AsyncSession, user_id: uuid.UUID) -> JourneyDefaults:
    defaults = await db.get(JourneyDefaults, user_id)
    if not defaults:
        raise NotFound("Journey defaults not found.")
    return defaults


async def put_defaults(db: AsyncSession, user: User, values: dict) -> JourneyDefaults:
    if values.get("default_contact_id"):
        await get_contact(db, user.id, values["default_contact_id"])
    defaults = await get_defaults(db, user.id)
    for field, value in values.items():
        setattr(defaults, field, value)
    await db.flush()
    return defaults
