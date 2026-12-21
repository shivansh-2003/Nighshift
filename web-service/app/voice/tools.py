"""Voice tools: JSON schemas plus handlers that call app/domain (never the DB directly).

Handlers are plain async functions over a ToolSession, so tests call them without Pipecat. Each is
scoped to the user from the voice token: the LLM never sees or supplies a user id, and no phone
number is ever returned to the LLM (so none reaches Langfuse traces).
"""

import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import wraps
from zoneinfo import ZoneInfo

import dateparser
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import SessionLocal
from app.core.errors import DomainError, NotFound
from app.domain import changes, contacts, journeys
from app.domain.events import local_time
from app.domain.journeys import OPEN
from app.domain.nlu_types import (
    DEFAULTABLE,
    PARAMS,
    JourneyChange,
    JourneyChangeSet,
    JourneyDraft,
    TravelMode,
)
from app.domain.users import get_defaults
from app.models import Actor, EmergencyContact, Journey, JourneyStatus, User, Via
from app.schemas import Draft
from app.schemas import Journey as JourneyOut
from app.voice.services import LANGUAGE_NAMES

Notify = Callable[[dict], Awaitable[None]]


@dataclass
class ToolSession:
    user_id: uuid.UUID
    timezone: str
    purpose: str  # create_journey | modify_journey
    journey_id: uuid.UUID | None  # the draft being built, or the journey being changed
    notify: Notify  # sends an RTVI server message to the browser


# --- shaping what the LLM sees ---


def contact_brief(c: EmergencyContact) -> dict:
    return {"id": str(c.id), "name": c.name, "relationship": c.relationship, "aliases": c.aliases}


def journey_brief(j: Journey, tz: str, names: dict[uuid.UUID, str]) -> dict:
    def t(dt: datetime | None) -> str | None:
        return local_time(dt, tz) if dt else None

    return {
        "status": j.status.value,
        "origin": j.origin_label,
        "destination": j.destination_label,
        "starts": t(j.start_at) or "now",
        "duration_min": j.expected_duration_min,
        "arrival": t(j.expected_arrival_at),
        "checkin_interval_min": j.checkin_interval_min,
        "checkin_count": j.checkin_count,
        "retry_attempts": j.retry_attempts,
        "escalation_contact": names.get(j.escalation_contact_id) if j.escalation_contact_id else None,
        "share_location": j.share_location,
        "travel_mode": j.travel_mode,
    }


def _readable_defaults(applied: dict, names: dict[uuid.UUID, str]) -> dict:
    return {
        k: names.get(v, "a removed contact") if k == "escalation_contact_id" else v
        for k, v in applied.items()
    }


async def _user(db: AsyncSession, s: ToolSession) -> User:
    user = await db.get(User, s.user_id)
    if not user:
        raise NotFound("Traveller not found.")
    return user


async def _names(
    db: AsyncSession, user_id: uuid.UUID
) -> tuple[Sequence[EmergencyContact], dict[uuid.UUID, str]]:
    saved = await contacts.list_contacts(db, user_id)
    return saved, {c.id: c.name for c in saved}


def _resolve(saved: Sequence[EmergencyContact], ref: str) -> uuid.UUID | dict:
    """A contact id, or an error for the LLM that lists who it could have meant."""
    if not saved:
        return {
            "error": "The traveller has no saved contacts. They need to add one on the Contacts page first."
        }
    match, candidates = contacts.resolve_contact(saved, ref)
    if match:
        return match.id
    return {
        "error": f"No single saved contact matches {ref!r}.",
        "saved_contacts": [c.name for c in candidates],
    }


async def _target_journey(db: AsyncSession, s: ToolSession) -> Journey | None:
    """The journey this session is about, or else the traveller's journey being monitored now."""
    if s.journey_id:
        journey = await journeys.get_journey(db, s.user_id, s.journey_id)
        if journey.status in OPEN:
            return journey
    return await db.scalar(
        select(Journey).where(
            Journey.user_id == s.user_id, Journey.status.in_((JourneyStatus.active, JourneyStatus.escalated))
        )
    )


def tool(
    fn: Callable[[ToolSession, dict], Awaitable[dict]],
) -> Callable[[ToolSession, dict], Awaitable[dict]]:
    """Turn domain and validation errors into a result the LLM can explain to the traveller."""

    @wraps(fn)
    async def wrapper(s: ToolSession, args: dict) -> dict:
        try:
            return await fn(s, args)
        except DomainError as e:
            return {"error": e.detail, **{k: v for k, v in e.extra.items() if k != "journey"}}
        except ValidationError as e:
            return {
                "error": "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors())
            }

    return wrapper


# --- handlers ---


async def traveller_context(db: AsyncSession, s: ToolSession) -> dict:
    user = await _user(db, s)
    defaults = await get_defaults(db, user.id)
    saved, names = await _names(db, user.id)
    journey = await _target_journey(db, s) if s.purpose == "modify_journey" else None
    return {
        "traveller_name": user.display_name,
        # The TTS voice speaks the profile language, so replies use it whatever the traveller speaks.
        "reply_language": LANGUAGE_NAMES[user.preferred_language],
        "timezone": user.timezone,
        "local_time_now": datetime.now(ZoneInfo(user.timezone)).isoformat(timespec="minutes"),
        "usual_settings": {
            "checkin_interval_min": defaults.checkin_interval_min,
            "checkin_count": defaults.checkin_count,
            "retry_attempts": defaults.retry_attempts,
            "escalation_contact": names.get(defaults.default_contact_id)
            if defaults.default_contact_id
            else None,
            "share_location": defaults.share_location,
        },
        "saved_contacts": [contact_brief(c) for c in saved],
        "journey": journey_brief(journey, user.timezone, names) if journey else None,
    }


@tool
async def get_traveller_context(s: ToolSession, _: dict) -> dict:
    async with SessionLocal() as db:
        return await traveller_context(db, s)


@tool
async def update_journey_draft(s: ToolSession, args: dict) -> dict:
    if s.purpose != "create_journey":
        return {"error": "This session changes an existing journey. Use propose_journey_changes."}
    async with SessionLocal() as db, db.begin():
        user = await _user(db, s)
        saved, names = await _names(db, user.id)
        args = dict(args)
        if ref := args.pop("contact_ref", None):
            resolved = _resolve(saved, ref)
            if isinstance(resolved, dict):
                return resolved
            args["escalation_contact_id"] = resolved
        patch = JourneyDraft.model_validate(args)
        if s.journey_id is None:
            journey = await journeys.create_draft(db, user, patch, Via.voice_web)
            s.journey_id = journey.id
        else:
            journey = await journeys.update_draft(db, user, s.journey_id, patch, None)
        view = await journeys.draft_view(db, user, journey)
        result = {
            "draft": journey_brief(journey, user.timezone, names),
            "missing_fields": view["missing_fields"],
            "defaults_applied": _readable_defaults(view["defaults_applied"], names),
        }
        # Same shape as the REST draft response, so the page renders either.
        message = {
            "type": "draft_updated",
            **Draft(journey=JourneyOut.model_validate(journey), **view).model_dump(mode="json"),
        }
    await s.notify(message)  # after commit, so a REST re-fetch sees the same draft
    return result


CLOCK = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?$")


def parse_time(phrase: str, tz: str, now: datetime | None = None) -> datetime | None:
    """Deterministic parsing of spoken times in the traveller's timezone. A bare clock time means
    the next one ("by 10:30" said at 10 PM is 10:30 PM; "at 9" is 9 AM tomorrow)."""
    local_now = (now or datetime.now(UTC)).astimezone(ZoneInfo(tz))
    text = phrase.casefold().strip()
    for prefix in ("by ", "at ", "around ", "till ", "until "):
        text = text.removeprefix(prefix)
    if m := CLOCK.match(text):
        hour, minute, meridiem = int(m[1]), int(m[2] or 0), m[3]
        if hour > 23 or minute > 59 or (meridiem and not 1 <= hour <= 12):
            return None
        if meridiem:
            hour = hour % 12 + (12 if meridiem.startswith("p") else 0)
        t = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        candidates = [
            t,
            *([t + timedelta(hours=12)] if not meridiem and hour < 12 else []),
            t + timedelta(days=1),
        ]
        return next(c for c in candidates if c > local_now)
    return dateparser.parse(
        text,
        settings={
            "TIMEZONE": tz,
            "RETURN_AS_TIMEZONE_AWARE": True,
            "PREFER_DATES_FROM": "future",
            "RELATIVE_BASE": local_now.replace(tzinfo=None),
        },
    )


@tool
async def resolve_time(s: ToolSession, args: dict) -> dict:
    when = parse_time(str(args.get("phrase", "")), s.timezone)
    if when is None:
        return {
            "error": f"Couldn't understand the time {args.get('phrase')!r}. Ask the traveller to rephrase."
        }
    minutes = round((when - datetime.now(UTC)).total_seconds() / 60)
    return {"iso": when.isoformat(), "local": local_time(when, s.timezone), "minutes_from_now": minutes}


@tool
async def request_on_screen_confirmation(s: ToolSession, _: dict) -> dict:
    if s.journey_id is None:
        return {"error": "There's no draft yet. Collect the journey details first."}
    async with SessionLocal() as db:
        journey = await journeys.get_journey(db, s.user_id, s.journey_id)
        if journey.status != JourneyStatus.draft:
            return {"error": f"This journey is already {journey.status.value}."}
        if missing := journeys.missing_fields(journey, await get_defaults(db, s.user_id)):
            return {"error": "Some details are still missing.", "missing_fields": missing}
    await s.notify({"type": "confirm_requested", "journey_id": str(s.journey_id)})
    return {"ok": True, "say": "Ask the traveller to tap Start journey on screen. Don't say it has started."}


@tool
async def propose_journey_changes(s: ToolSession, args: dict) -> dict:
    async with SessionLocal() as db, db.begin():
        user = await _user(db, s)
        journey = await _target_journey(db, s)
        if journey is None:
            return {"error": "There's no journey in progress to change."}
        saved, names = await _names(db, user.id)
        items: list[JourneyChange] = []
        for raw in args.get("changes") or []:
            raw = dict(raw)
            kind = raw.pop("type", None)
            if kind not in PARAMS:
                return {"error": f"Unknown change type {kind!r}."}
            if ref := raw.pop("contact_ref", None):
                resolved = _resolve(saved, ref)
                if isinstance(resolved, dict):
                    return resolved
                raw["contact_id"] = str(resolved)
            allowed = PARAMS[kind].model_fields
            items.append(JourneyChange(type=kind, params={k: v for k, v in raw.items() if k in allowed}))
        cs = JourneyChangeSet(changes=items, utterance=args.get("utterance"))
        applied, proposal, journey = await changes.propose_changes(
            db, user, journey.id, cs, Via.voice_web, None
        )
        s.journey_id = journey.id
        result = {
            "applied_now": [c.type for c in applied],
            "awaiting_on_screen_confirmation": [c.type for c in proposal_changes(proposal)],
            "journey": journey_brief(journey, user.timezone, names),
        }
        journey_json = JourneyOut.model_validate(journey).model_dump(mode="json")
        proposal_id = str(proposal.id) if proposal else None
    await s.notify({"type": "journey_updated", "journey": journey_json})
    if proposal_id:
        await s.notify(
            {"type": "proposal_created", "journey_id": journey_json["id"], "proposal_id": proposal_id}
        )
    return result


def proposal_changes(proposal) -> list[JourneyChange]:
    return [JourneyChange.model_validate(c) for c in proposal.change["changes"]] if proposal else []


@tool
async def revert_last_change(s: ToolSession, _: dict) -> dict:
    async with SessionLocal() as db, db.begin():
        user = await _user(db, s)
        journey = await _target_journey(db, s)
        if journey is None:
            return {"error": "There's no journey in progress to change."}
        journey = await changes.revert_last_change(db, user, journey.id, Via.voice_web)
        _, names = await _names(db, user.id)
        result = {"reverted": True, "journey": journey_brief(journey, user.timezone, names)}
        journey_json = JourneyOut.model_validate(journey).model_dump(mode="json")
    await s.notify({"type": "journey_updated", "journey": journey_json})
    return result


@tool
async def request_sos(s: ToolSession, args: dict) -> dict:
    """Safety rule 7: records the request and says so honestly. Nothing here contacts anyone."""
    async with SessionLocal() as db, db.begin():
        journey = await _target_journey(db, s)
        if journey:
            await journeys.request_sos(db, journey, Actor.traveller_voice_web, args.get("note"))
    await s.notify({"type": "sos_recorded", "journey_id": str(journey.id) if journey else None})
    return {
        "recorded": journey is not None,
        "say": journeys.SOS_MESSAGE if journey else "If you are in immediate danger, call 112 now.",
    }


# --- schemas (stable across sessions, so they stay in the cached prompt prefix) ---

_CHANGE_TYPES = list(PARAMS)
_TRAVEL_MODES = [m.value for m in TravelMode]
_ISO = "ISO 8601 timestamp with offset, from resolve_time"
_CONTACT_REF = "A saved name or alias as is, or the relationship in English ('sister' for behen or didi)"

SCHEMAS: list[dict] = [
    {
        "name": "get_traveller_context",
        "description": "Traveller's name, local time, usual settings, saved contacts and current journey.",
        "properties": {},
        "required": [],
    },
    {
        "name": "update_journey_draft",
        "description": "Save journey details as soon as the traveller says them. Send only what they said. "
        "Returns the draft, missing_fields and defaults_applied.",
        "properties": {
            "origin_label": {"type": "string", "description": "Where they start, e.g. 'Office'"},
            "destination_label": {"type": "string", "description": "Where they're going, e.g. 'Home'"},
            "start_at": {"type": "string", "description": f"Only if not leaving now. {_ISO}"},
            "expected_duration_min": {"type": "integer", "minimum": 5, "maximum": 720},
            "expected_arrival_at": {"type": "string", "description": _ISO},
            "checkin_interval_min": {
                "type": "integer",
                "minimum": 5,
                "maximum": 120,
                "description": "Minutes between scheduled check-in calls ('call me every 15 minutes')",
            },
            "checkin_count": {
                "type": "integer",
                "minimum": 1,
                "maximum": 12,
                "description": "How many scheduled check-in calls. NOT retries.",
            },
            "retry_attempts": {
                "type": "integer",
                "minimum": 0,
                "maximum": 5,
                "description": "Retries after a missed check-in ('if I don't respond after two attempts' = 2)",
            },
            "contact_ref": {
                "type": "string",
                "description": _CONTACT_REF,
            },
            "share_location": {"type": "boolean"},
            "travel_mode": {"type": "string", "enum": _TRAVEL_MODES},
            "instructions": {"type": "string"},
        },
        "required": [],
    },
    {
        "name": "resolve_time",
        "description": "Turn a spoken time ('in 20 minutes', 'by 10:30') into a timestamp. Always use this.",
        "properties": {
            "phrase": {
                "type": "string",
                "description": "In English, translated if needed: 'in 20 minutes', 'by 10:30 PM'",
            }
        },
        "required": ["phrase"],
    },
    {
        "name": "request_on_screen_confirmation",
        "description": "Highlight the Start journey button. Does not start the journey.",
        "properties": {},
        "required": [],
    },
    {
        "name": "propose_journey_changes",
        "description": "Change the journey in progress. Put every change from one sentence in one call.",
        "properties": {
            "changes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string", "enum": _CHANGE_TYPES},
                        "minutes": {
                            "type": "integer",
                            "description": "extend_eta, pause_checkins, set_checkin_interval",
                        },
                        "arrival_at": {"type": "string", "description": f"set_arrival. {_ISO}"},
                        "destination_label": {"type": "string", "description": "change_destination"},
                        "contact_ref": {
                            "type": "string",
                            "description": f"set_escalation_contact. {_CONTACT_REF}",
                        },
                        "note": {"type": "string", "description": "report_route_change, report_travel_mode"},
                        "travel_mode": {
                            "type": "string",
                            "enum": _TRAVEL_MODES,
                            "description": "report_travel_mode",
                        },
                    },
                    "required": ["type"],
                },
            },
            "utterance": {"type": "string", "description": "The traveller's words"},
        },
        "required": ["changes"],
    },
    {
        "name": "revert_last_change",
        "description": "Undo the most recent change to the journey.",
        "properties": {},
        "required": [],
    },
    {
        "name": "request_sos",
        "description": "The traveller says they're in danger or need help. Call immediately.",
        "properties": {"note": {"type": "string"}},
        "required": [],
    },
]

HANDLERS: dict[str, Callable[[ToolSession, dict], Awaitable[dict]]] = {
    "get_traveller_context": get_traveller_context,
    "update_journey_draft": update_journey_draft,
    "resolve_time": resolve_time,
    "request_on_screen_confirmation": request_on_screen_confirmation,
    "propose_journey_changes": propose_journey_changes,
    "revert_last_change": revert_last_change,
    "request_sos": request_sos,
}
assert set(HANDLERS) == {s["name"] for s in SCHEMAS}
assert set(DEFAULTABLE) <= set(JourneyDraft.model_fields)
