"""Browser voice sessions."""

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models import (
    VoicePurpose,
)


class VoiceSessionRequest(BaseModel):
    purpose: VoicePurpose
    journey_id: uuid.UUID | None = None


class VoiceSession(BaseModel):
    ws_url: str
    token: str
    expires_at: datetime
