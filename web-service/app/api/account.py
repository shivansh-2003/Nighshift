"""Auth, profile and journey defaults."""

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from app.core.auth import (
    CurrentUser,
    auth_rate_limit,
    client_ip,
    end_session,
    passwords,
    rotate_session,
    start_session,
)
from app.core.db import DB
from app.core.errors import Unauthorized
from app.domain import consent, users
from app.models import User
from app.schemas import CodeIn, Defaults, Profile, ProfileUpdate, SignIn, SignUp

router = APIRouter()
# Verified against when the email is unknown, so a miss takes as long as a wrong password.
_DUMMY_HASH = passwords.hash("not-a-real-password")


@router.post("/auth/sign-up", response_model=Profile, status_code=201, tags=["auth"])
async def sign_up(body: SignUp, request: Request, response: Response, db: DB) -> User:
    await auth_rate_limit.check(f"sign-up:{client_ip(request)}")
    user = await users.create_user(
        db,
        email=body.email,
        password_hash=passwords.hash(body.password),
        display_name=body.display_name,
        timezone=body.timezone,
    )
    await start_session(db, user, request, response)
    return user


@router.post("/auth/sign-in", response_model=Profile, tags=["auth"])
async def sign_in(body: SignIn, request: Request, response: Response, db: DB) -> User:
    await auth_rate_limit.check(f"sign-in:{client_ip(request)}")
    await auth_rate_limit.check(f"sign-in:{body.email.lower()}")
    user = await db.scalar(select(User).where(User.email == body.email.lower()))
    stored = user.password_hash if user and user.password_hash else _DUMMY_HASH
    if not passwords.verify(body.password, stored) or not user:
        raise Unauthorized("Email or password is incorrect.")
    await start_session(db, user, request, response)
    return user


@router.post("/auth/refresh", response_model=Profile, tags=["auth"])
async def refresh(request: Request, response: Response, db: DB) -> User:
    return await rotate_session(db, request, response)


@router.post("/auth/sign-out", status_code=204, tags=["auth"])
async def sign_out(request: Request, response: Response, db: DB) -> None:
    await end_session(db, request, response)


@router.get("/auth/me", response_model=Profile, tags=["auth"])
@router.get("/me/profile", response_model=Profile, tags=["profile"])
async def me(user: CurrentUser) -> User:
    return user


@router.patch("/me/profile", response_model=Profile, tags=["profile"])
async def update_profile(body: ProfileUpdate, user: CurrentUser, db: DB) -> User:
    return await users.update_profile(db, user, body.model_dump(exclude_unset=True))


@router.post("/me/phone/code", status_code=204, tags=["profile"])
async def send_phone_code(user: CurrentUser, db: DB) -> None:
    await consent.send_phone_code(db, user)


@router.post("/me/phone/verify", response_model=Profile, tags=["profile"])
async def verify_phone(body: CodeIn, user: CurrentUser, db: DB) -> User:
    return await consent.verify_phone(db, user, body.code)


@router.get("/me/journey-defaults", response_model=Defaults, tags=["profile"])
async def get_defaults(user: CurrentUser, db: DB) -> object:
    return await users.get_defaults(db, user.id)


@router.put("/me/journey-defaults", response_model=Defaults, tags=["profile"])
async def put_defaults(body: Defaults, user: CurrentUser, db: DB) -> object:
    return await users.put_defaults(db, user, body.model_dump())
