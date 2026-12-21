"""First-party auth: Argon2 passwords, a short-lived access JWT and a rotating refresh token,
all in HttpOnly cookies, plus double-submit CSRF and a sign-in rate limit.

Swapping to Supabase/Clerk means replacing `current_user` (verify the provider JWT) and the
sign-in routes; nothing else reads cookies or tokens.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, Request, Response
from pwdlib import PasswordHash
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import DB, SessionLocal
from app.core.errors import Forbidden, TooManyRequests, Unauthorized
from app.models import AuthSession, RateLimitHit, User

ACCESS_COOKIE, REFRESH_COOKIE, CSRF_COOKIE = "ns_access", "ns_refresh", "ns_csrf"
CSRF_HEADER = "x-csrf-token"
REFRESH_PATH = "/api/v1/auth"

passwords = PasswordHash.recommended()  # Argon2id


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def now() -> datetime:
    return datetime.now(UTC)


# --- cookies and sessions ---


def _set_cookies(response: Response, user_id: uuid.UUID, refresh_token: str) -> None:
    access = jwt.encode(
        {"sub": str(user_id), "exp": now() + timedelta(minutes=settings.access_token_ttl_min)},
        settings.jwt_secret,
        algorithm="HS256",
    )
    common = {"secure": settings.secure_cookies, "samesite": "lax"}
    response.set_cookie(
        ACCESS_COOKIE, access, httponly=True, max_age=settings.access_token_ttl_min * 60, **common
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        httponly=True,
        path=REFRESH_PATH,
        max_age=settings.refresh_token_ttl_days * 86400,
        **common,
    )
    # Readable by the web app, echoed back in the X-CSRF-Token header (double submit).
    response.set_cookie(
        CSRF_COOKIE, secrets.token_urlsafe(24), max_age=settings.refresh_token_ttl_days * 86400, **common
    )


def clear_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE)
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH)
    response.delete_cookie(CSRF_COOKIE)


async def start_session(db: DB, user: User, request: Request, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    db.add(
        AuthSession(
            user_id=user.id,
            refresh_token_hash=sha256(token),
            expires_at=now() + timedelta(days=settings.refresh_token_ttl_days),
            user_agent=request.headers.get("user-agent"),
            ip=client_ip(request),
        )
    )
    _set_cookies(response, user.id, token)


REUSE_GRACE = timedelta(seconds=10)  # two tabs refreshing at once present the same old token


async def revoke_if_reused(db: DB, tokenHash: str) -> None:
    """A refresh token that was already rotated away is being presented again: someone has a stolen
    copy. End that session so neither the thief's newer token nor the owner's keeps working.
    Done in its own transaction because the request is about to fail and roll back."""
    reused = await db.scalar(select(AuthSession).where(AuthSession.previous_refresh_hash == tokenHash))
    if reused and not reused.revoked_at and reused.updated_at < now() - REUSE_GRACE:
        async with SessionLocal() as other, other.begin():
            await other.execute(
                update(AuthSession).where(AuthSession.id == reused.id).values(revoked_at=now())
            )


async def rotate_session(db: DB, request: Request, response: Response) -> User:
    token = request.cookies.get(REFRESH_COOKIE)
    session = token and await db.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == sha256(token)).with_for_update()
    )
    if not session and token:
        await revoke_if_reused(db, sha256(token))
    if not session or session.revoked_at or session.expires_at <= now():
        clear_cookies(response)
        raise Unauthorized("Your session has ended. Please sign in again.")
    new_token = secrets.token_urlsafe(32)
    session.previous_refresh_hash = session.refresh_token_hash
    session.refresh_token_hash = sha256(new_token)
    session.expires_at = now() + timedelta(days=settings.refresh_token_ttl_days)
    _set_cookies(response, session.user_id, new_token)
    user = await db.get(User, session.user_id)
    if not user:
        raise Unauthorized("Your session has ended. Please sign in again.")
    return user


async def end_session(db: DB, request: Request, response: Response) -> None:
    if token := request.cookies.get(REFRESH_COOKIE):
        session = await db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == sha256(token)))
        if session and not session.revoked_at:
            session.revoked_at = now()
    clear_cookies(response)


# --- request dependencies ---


def token_user_id(request: Request) -> uuid.UUID:
    """The signed-in user's id from the access cookie, without a DB round trip."""
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        raise Unauthorized("Sign in required.")
    try:
        return uuid.UUID(jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError) as e:
        raise Unauthorized("Session expired.") from e


async def current_user(request: Request, db: DB) -> User:
    user = await db.get(User, token_user_id(request))
    if not user:
        raise Unauthorized("Sign in required.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def csrf_protect(request: Request) -> None:
    """Cookie-authenticated state changes must echo the CSRF cookie in a header."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    if ACCESS_COOKIE not in request.cookies and REFRESH_COOKIE not in request.cookies:
        return  # not cookie-authenticated (e.g. sign-in); nothing to forge
    cookie, header = request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER)
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise Forbidden("Missing or invalid CSRF token.")


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "?")


class RateLimit:
    """Sliding window per key, counted in Postgres so every instance shares it. The attempt is recorded
    in its own transaction, so a rejected request still counts."""

    def __init__(self, limit: int, window_sec: int) -> None:
        self.limit, self.window = limit, window_sec

    async def check(self, key: str) -> None:
        async with SessionLocal() as db, db.begin():
            since = now() - timedelta(seconds=self.window)
            used = await db.scalar(
                select(func.count())
                .select_from(RateLimitHit)
                .where(RateLimitHit.key == key, RateLimitHit.hit_at > since)
            )
            db.add(RateLimitHit(key=key))
        if (used or 0) >= self.limit:
            raise TooManyRequests("Too many attempts. Try again in a minute.")


async def purge_rate_limits(db: AsyncSession) -> None:
    await db.execute(delete(RateLimitHit).where(RateLimitHit.hit_at < now() - timedelta(hours=1)))


auth_rate_limit = RateLimit(limit=settings.auth_rate_limit_per_min, window_sec=60)
