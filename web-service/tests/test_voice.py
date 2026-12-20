"""M6 voice: tool handlers against the real DB with a fake browser channel, LLM params, providers, tokens."""

import uuid

import pytest
from pipecat.transcriptions.language import Language

from app.core.config import settings
from app.core.db import SessionLocal
from app.voice import services
from app.voice.session import build_tools, consume_token
from app.voice.tools import HANDLERS, ToolSession, get_traveller_context
from tests.conftest import add_contact, start_journey


class Browser:
    """Collects RTVI server messages the tools send."""

    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def __call__(self, message: dict) -> None:
        self.messages.append(message)

    def types(self) -> list[str]:
        return [m["type"] for m in self.messages]


async def session(
    c, purpose: str = "create_journey", journey_id: str | None = None
) -> tuple[ToolSession, Browser]:
    me = (await c.get("/api/v1/auth/me")).json()
    browser = Browser()
    return ToolSession(
        uuid.UUID(me["id"]), me["timezone"], purpose, uuid.UUID(journey_id) if journey_id else None, browser
    ), browser


async def call(s: ToolSession, name: str, **args) -> dict:
    return await HANDLERS[name](s, args)


def test_llm_sends_reasoning_effort_none(monkeypatch):
    """gpt-6-luna only does tool calling on Chat Completions with reasoning_effort=none."""
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    params = services.make_llm().build_chat_completion_params(
        {"messages": [], "tools": [], "tool_choice": "auto"}
    )
    assert params["reasoning_effort"] == "none" and params["model"] == "gpt-6-luna"


@pytest.mark.parametrize(
    ("stt", "tts"), [("sarvam", "sarvam"), ("elevenlabs", "elevenlabs"), ("assemblyai", "smallest")]
)
def test_providers_switch_by_env(monkeypatch, stt, tts):
    monkeypatch.setattr(settings, "stt_provider", stt)
    monkeypatch.setattr(settings, "tts_provider", tts)
    for key in ("sarvam_api_key", "elevenlabs_api_key", "assemblyai_api_key", "smallest_api_key"):
        monkeypatch.setattr(settings, key, "test-key")
    monkeypatch.setattr(settings, "elevenlabs_voice_id", "voice")
    assert stt.lower() in type(services.make_stt("hi")).__name__.lower()
    tts_service = services.make_tts("hi")
    assert tts.lower() in type(tts_service).__name__.lower()
    if tts == "sarvam":
        assert tts_service._settings.model == "bulbul:v4-flash"


async def test_agent_replies_in_the_profile_language(asha):
    """The voice is tuned to the profile language, so the agent is told to reply in it."""
    s, _ = await session(asha)
    assert (await get_traveller_context(s, {}))["reply_language"] == "English"
    await asha.patch("/api/v1/me/profile", json={"preferred_language": "hi"})
    assert (await get_traveller_context(s, {}))["reply_language"] == "Hindi"


def test_assemblyai_expects_hinglish(monkeypatch):
    """AssemblyAI only transcribes Hindi and code-switching when told to expect it."""
    monkeypatch.setattr(settings, "stt_provider", "assemblyai")
    monkeypatch.setattr(settings, "assemblyai_api_key", "test-key")
    assert services.make_stt("hi")._settings.language_codes == [Language.HI_IN, Language.EN_IN]
    assert services.make_stt("en")._settings.language_codes == [Language.EN_IN, Language.HI_IN]


def test_tool_schemas_build():
    s = ToolSession(uuid.uuid4(), "UTC", "create_journey", None, Browser())
    assert {t.name for t in build_tools(s).standard_tools} == set(HANDLERS)


async def test_office_to_home_by_voice_matches_the_form(asha):
    priya = await add_contact(asha)
    s, browser = await session(asha)

    ctx = await call(s, "get_traveller_context")
    assert [c["name"] for c in ctx["saved_contacts"]] == ["Priya Sharma"]
    assert "phone" not in str(ctx)  # phone numbers never reach the LLM

    # "I'm going from my office to home. It usually takes 45 minutes. Call me every 15 minutes. If I don't
    # respond after two attempts, notify my sister and share my last known location."
    r = await call(
        s,
        "update_journey_draft",
        origin_label="Office",
        destination_label="Home",
        expected_duration_min=45,
        checkin_interval_min=15,
        retry_attempts=2,
        contact_ref="my sister",
        share_location=True,
    )
    assert r["missing_fields"] == []
    assert r["defaults_applied"] == {"checkin_count": 3}  # the bot offers "your usual is 3 calls"
    assert r["draft"]["escalation_contact"] == "Priya Sharma"
    assert (
        browser.types() == ["draft_updated"] and browser.messages[0]["journey"]["created_via"] == "voice_web"
    )

    assert (await call(s, "update_journey_draft", checkin_count=3))["defaults_applied"] == {}
    assert (await call(s, "request_on_screen_confirmation"))["ok"]
    assert browser.types()[-1] == "confirm_requested"

    # Only the on-screen tap confirms. The result has the same shape as a form-created journey.
    voice = (await asha.post(f"/api/v1/journeys/{s.journey_id}/confirm")).json()
    await asha.post(f"/api/v1/journeys/{s.journey_id}/complete")
    form = await start_journey(asha, priya["id"], expected_duration_min=45, share_location=True)
    same = (
        "origin_label",
        "destination_label",
        "expected_duration_min",
        "checkin_interval_min",
        "checkin_count",
        "retry_attempts",
        "retry_gap_min",
        "escalation_contact_id",
        "share_location",
        "status",
    )
    assert {k: voice["journey"][k] for k in same} == {k: form["journey"][k] for k in same}
    assert len(voice["checkins"]) == len(form["checkins"]) == 3
    assert (voice["journey"]["created_via"], form["journey"]["created_via"]) == ("voice_web", "form")


async def test_unknown_contact_lists_saved_names(asha):
    await add_contact(asha)
    s, browser = await session(asha)
    r = await call(s, "update_journey_draft", destination_label="Home", contact_ref="my brother")
    assert r["saved_contacts"] == ["Priya Sharma"] and s.journey_id is None and browser.messages == []


async def test_invalid_values_come_back_as_errors(asha):
    s, _ = await session(asha)
    r = await call(s, "update_journey_draft", checkin_interval_min=1)
    assert "checkin_interval_min" in r["error"]


async def test_voice_changes_on_an_active_journey(asha):
    priya = await add_contact(asha, "Priya Sharma", "sister")
    mom = await add_contact(asha, "Meena", "mother", "+919811111111", aliases=["mummy"])
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    s, browser = await session(asha, "modify_journey", jid)

    # "My cab is taking a different road. Give me 20 more minutes, and if I don't answer, call mummy."
    r = await call(
        s,
        "propose_journey_changes",
        utterance="...",
        changes=[
            {"type": "report_route_change", "note": "Cab is taking a different road"},
            {"type": "extend_eta", "minutes": 20},
            {"type": "set_escalation_contact", "contact_ref": "mummy"},
        ],
    )
    assert r["applied_now"] == ["report_route_change", "extend_eta"]
    assert r["awaiting_on_screen_confirmation"] == ["set_escalation_contact"]
    assert browser.types() == ["journey_updated", "proposal_created"]
    detail = (await asha.get(f"/api/v1/journeys/{jid}")).json()
    assert detail["proposal"]["changes"][0]["params"] == {"contact_id": mom["id"]}
    assert ("route_change_reported", "user_reported", "traveller_voice_web") in [
        (e["kind"], e["provenance"], e["actor"]) for e in detail["events"]
    ]

    # "I'm getting off the metro and taking an auto from here." keeps the journey active.
    r = await call(
        s, "propose_journey_changes", changes=[{"type": "report_travel_mode", "travel_mode": "auto"}]
    )
    assert r["journey"]["status"] == "active" and r["journey"]["travel_mode"] == "auto"

    assert (await call(s, "revert_last_change"))["reverted"]

    # "I need help right now."
    r = await call(s, "request_sos", note="I need help right now")
    assert r["recorded"] and "112" in r["say"] and "dispatched" not in r["say"]
    events = (await asha.get(f"/api/v1/journeys/{jid}")).json()["events"]
    assert events[-1]["kind"] == "help_requested"


async def test_create_session_cannot_edit_a_live_journey(asha):
    s, _ = await session(asha, "modify_journey")
    assert (
        "propose_journey_changes" in (await call(s, "update_journey_draft", destination_label="x"))["error"]
    )
    assert (
        "no journey"
        in (await call(s, "propose_journey_changes", changes=[{"type": "extend_eta", "minutes": 5}]))["error"]
    )


async def test_voice_session_token_is_single_use(asha):
    r = await asha.post("/api/v1/voice/sessions", json={"purpose": "create_journey"})
    assert r.status_code == 201 and r.json()["ws_url"].endswith(r.json()["token"])
    token = r.json()["token"]
    async with SessionLocal() as db, db.begin():
        assert await consume_token(db, token)
    async with SessionLocal() as db, db.begin():
        assert await consume_token(db, token) is None
        assert await consume_token(db, "made-up") is None


async def test_modify_token_needs_an_open_journey(asha, ravi):
    assert (await asha.post("/api/v1/voice/sessions", json={"purpose": "modify_journey"})).status_code == 422
    priya = await add_contact(asha)
    jid = (await start_journey(asha, priya["id"]))["journey"]["id"]
    body = {"purpose": "modify_journey", "journey_id": jid}
    assert (await ravi.post("/api/v1/voice/sessions", json=body)).status_code == 404
    assert (await asha.post("/api/v1/voice/sessions", json=body)).status_code == 201
    await asha.post(f"/api/v1/journeys/{jid}/complete")
    assert (await asha.post("/api/v1/voice/sessions", json=body)).status_code == 422
