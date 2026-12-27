"""Links and codes that are worked out from a row's id and a secret, so the database holds nothing that
opens a page. Changing LINK_SECRET breaks every link already sent."""

import base64
import hashlib
import hmac
import uuid

from app.core.config import settings


def _digest(purpose: str, rowId: uuid.UUID) -> bytes:
    return hmac.new(settings.link_secret.encode(), f"{purpose}:{rowId}".encode(), hashlib.sha256).digest()


def token(purpose: str, rowId: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(rowId.bytes + _digest(purpose, rowId)[:16]).rstrip(b"=").decode()


def read(purpose: str, value: str) -> uuid.UUID | None:
    """The row id, or None if we never made this token for this purpose."""
    try:
        raw = base64.urlsafe_b64decode(value + "=")
    except ValueError:
        return None
    if len(raw) != 32:
        return None
    rowId = uuid.UUID(bytes=raw[:16])
    return rowId if hmac.compare_digest(raw[16:], _digest(purpose, rowId)[:16]) else None


def url(purpose: str, rowId: uuid.UUID) -> str:
    """After the #, so browsers never send it to a server or in a Referer."""
    return f"{settings.public_web_base.rstrip('/')}/{purpose}#{token(purpose, rowId)}"


def code(rowId: uuid.UUID) -> str:
    return f"{int.from_bytes(_digest('code', rowId)[:8]) % 1_000_000:06d}"
