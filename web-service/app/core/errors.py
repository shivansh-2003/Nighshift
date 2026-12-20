"""Domain errors, rendered as RFC 9457 problem details."""

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class DomainError(Exception):
    status = 400
    title = "Bad request"

    def __init__(self, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extra = extra


class NotFound(DomainError):
    status, title = 404, "Not found"


class Conflict(DomainError):
    status, title = 409, "Conflict"


class VersionConflict(Conflict):
    """The caller's base_version is stale; the API puts the current journey in the body."""

    def __init__(self, journey: Any) -> None:
        super().__init__(
            "This journey changed since you last loaded it. Review the latest version and try again."
        )
        # Snapshot now: the transaction rolls back (expiring the ORM object) before the handler runs.
        self.journey = {c.key: getattr(journey, c.key) for c in journey.__table__.columns}


class Invalid(DomainError):
    status, title = 422, "Invalid request"


class Unauthorized(DomainError):
    status, title = 401, "Unauthorized"


class Forbidden(DomainError):
    status, title = 403, "Forbidden"


class TooManyRequests(DomainError):
    status, title = 429, "Too many requests"


async def problem_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    return JSONResponse(
        # Standard members last, so an extra field can never override them.
        {**exc.extra, "type": "about:blank", "title": exc.title, "status": exc.status, "detail": exc.detail},
        status_code=exc.status,
        media_type="application/problem+json",
    )
