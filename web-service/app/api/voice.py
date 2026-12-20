from fastapi import APIRouter

from app.core.auth import CurrentUser
from app.core.config import settings
from app.core.db import DB
from app.schemas import VoiceSession, VoiceSessionRequest
from app.voice.session import issue_token

router = APIRouter(prefix="/voice", tags=["voice"])


@router.post("/sessions", response_model=VoiceSession, status_code=201)
async def create_voice_session(body: VoiceSessionRequest, user: CurrentUser, db: DB) -> VoiceSession:
    token, expires_at = await issue_token(db, user, body.purpose, body.journey_id)
    return VoiceSession(
        ws_url=f"{settings.public_ws_base}/ws/voice?token={token}", token=token, expires_at=expires_at
    )
