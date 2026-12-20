"""Browser voice sessions: one-time tokens, the /ws/voice route and the Pipecat pipeline (§8)."""

import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, WebSocket
from langfuse import propagate_attributes
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.workers.runner import WorkerRunner
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import observability
from app.core.auth import sha256
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.errors import Invalid
from app.domain import journeys
from app.domain.events import local_time
from app.domain.journeys import OPEN
from app.models import JourneyStatus, User, VoicePurpose, VoiceSessionToken
from app.voice import services
from app.voice.prompts import SYSTEM_PROMPT, session_context
from app.voice.tools import HANDLERS, SCHEMAS, ToolSession, traveller_context

log = logging.getLogger(__name__)
router = APIRouter()
TOKEN_TTL = timedelta(seconds=60)
IDLE_TIMEOUT_SEC = 90
MAX_SESSION_SEC = 600
accepting = True  # set False on shutdown so deploys drain


# --- one-time tokens (cookies aren't reliable on cross-origin websockets) ---


async def issue_token(
    db: AsyncSession, user: User, purpose: VoicePurpose, journey_id: uuid.UUID | None
) -> tuple[str, datetime]:
    if purpose == VoicePurpose.modify_journey:
        if not journey_id:
            raise Invalid("journey_id is required to change a journey by voice.")
        journey = await journeys.get_journey(db, user.id, journey_id)
        if journey.status not in OPEN:
            raise Invalid(f"This journey is {journey.status.value}; it can't be changed.")
    elif journey_id:
        draft = await journeys.get_journey(db, user.id, journey_id)  # continue a form draft by voice
        if draft.status != JourneyStatus.draft:
            raise Invalid("Only a draft can be continued by voice.")
    token, expires_at = secrets.token_urlsafe(32), datetime.now(UTC) + TOKEN_TTL
    db.add(
        VoiceSessionToken(
            token_hash=sha256(token),
            user_id=user.id,
            purpose=purpose,
            journey_id=journey_id,
            expires_at=expires_at,
        )
    )
    await db.flush()
    return token, expires_at


async def consume_token(db: AsyncSession, token: str) -> VoiceSessionToken | None:
    row = await db.scalar(
        select(VoiceSessionToken)
        .where(
            VoiceSessionToken.token_hash == sha256(token),
            VoiceSessionToken.used_at.is_(None),
            VoiceSessionToken.expires_at > datetime.now(UTC),
        )
        .with_for_update()
    )
    if row:
        row.used_at = datetime.now(UTC)
    return row


# --- websocket ---


@router.websocket("/ws/voice")
async def voice_ws(websocket: WebSocket, token: str = "") -> None:
    # Accept first: closing before accept() becomes a bare HTTP 403 and the client never sees why.
    await websocket.accept()
    if not accepting:
        await websocket.close(code=1013, reason="Server restarting, try again")
        return
    async with SessionLocal() as db, db.begin():
        row = await consume_token(db, token)
        user = row and await db.get(User, row.user_id)
    if not row or not user:
        await websocket.close(code=4401, reason="Invalid or expired voice token")
        return
    await run_session(websocket, user, row.purpose.value, row.journey_id)


def build_tools(session: ToolSession) -> ToolsSchema:
    def bind(name: str):  # noqa: ANN202
        async def handler(params: FunctionCallParams) -> None:
            await params.result_callback(await HANDLERS[name](session, dict(params.arguments)))

        return handler

    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                s["name"], s["description"], s["properties"], s["required"], handler=bind(s["name"])
            )
            for s in SCHEMAS
        ]
    )


async def run_session(websocket: WebSocket, user: User, purpose: str, journey_id: uuid.UUID | None) -> None:
    """One Pipecat pipeline per websocket; cleaned up when the browser disconnects."""
    session_id = str(uuid.uuid4())
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=ProtobufFrameSerializer(),
            session_timeout=MAX_SESSION_SEC,
        ),
    )
    worker: PipelineWorker | None = None

    async def notify(message: dict) -> None:
        if worker:
            await worker.rtvi.send_server_message(message)

    tool_session = ToolSession(
        user_id=user.id, timezone=user.timezone, purpose=purpose, journey_id=journey_id, notify=notify
    )
    async with SessionLocal() as db:
        facts = await traveller_context(db, tool_session)

    context = LLMContext(
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},  # stable, cacheable prefix
            {"role": "system", "content": session_context(purpose, facts)},
        ],
        tools=build_tools(tool_session),
    )
    user_agg, assistant_agg = LLMContextAggregatorPair(
        context, user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer())
    )
    pipeline = Pipeline(
        [
            transport.input(),
            services.make_stt(user.preferred_language),
            user_agg,
            services.make_llm(),
            services.make_tts(user.preferred_language),
            transport.output(),
            assistant_agg,
        ]
    )
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(audio_in_sample_rate=16000, enable_metrics=True, enable_usage_metrics=True),
        enable_tracing=observability.langfuse is not None,
        conversation_id=session_id,
        idle_timeout_secs=IDLE_TIMEOUT_SEC,
    )
    runner = WorkerRunner(handle_sigint=False)

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(_rtvi) -> None:  # noqa: ANN001
        await worker.queue_frames([LLMRunFrame()])

    @worker.rtvi.event_handler("on_client_message")
    async def on_client_message(_rtvi, message) -> None:  # noqa: ANN001
        # The page tells us it confirmed; we check the DB rather than trust the message.
        if message.type != "journey_confirmed" or not tool_session.journey_id:
            return
        async with SessionLocal() as db:
            journey = await journeys.get_journey(db, user.id, tool_session.journey_id)
            checkins = await journeys.get_checkins(db, journey.id)
        if journey.status not in OPEN:
            return
        first = journeys.next_checkin_at(checkins)
        state = "is active" if journey.status == JourneyStatus.active else "is scheduled"
        note = f"The traveller tapped Start journey. The journey {state}." + (
            f" First check-in at {local_time(first, user.timezone)}." if first else ""
        )
        context.add_message(
            {"role": "developer", "content": note + " Tell them in one sentence, then say goodbye."}
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(_transport, _client) -> None:  # noqa: ANN001
        await runner.cancel()

    await runner.add_workers(worker)
    # One Langfuse trace per voice session. Pipecat's spans are created inside this context, so every
    # one of them carries these attributes. Internal ids only: never email, phone or names here.
    call_type = "web_create_journey" if purpose == "create_journey" else "web_modify_journey"
    with propagate_attributes(
        user_id=str(user.id),
        session_id=session_id,
        trace_name=call_type,
        tags=[call_type, f"stt:{settings.stt_provider}", f"tts:{settings.tts_provider}"],
        metadata={
            "call_type": call_type,
            "journey_id": str(journey_id or ""),
            "language": user.preferred_language,
            "stt_provider": settings.stt_provider,
            "tts_provider": settings.tts_provider,
        },
    ):
        await runner.run()
    log.info("voice session %s ended", session_id)
