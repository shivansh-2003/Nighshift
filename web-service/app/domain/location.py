"""The traveller's last known position: only the newest is kept, and its age is always said."""

import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import SessionLocal
from app.domain.events import local_time, record, touch
from app.models import Actor, Journey, JourneyStatus, Provenance

log = logging.getLogger(__name__)
FRESH = timedelta(minutes=15)
ROUGH_M = 500  # less exact than this is called an approximate area
GEOCODE_TIMEOUT_SEC = 3
transport: httpx.AsyncBaseTransport | None = None  # the tests put a fake here


async def save(
    db: AsyncSession, journey: Journey, lat: float, lng: float, accuracy_m: float, captured_at: datetime
) -> bool:
    """False: ignored. Doesn't bump the version: a position every 30 s would invalidate the traveller's own
    edits and flood the voice service."""
    if journey.status not in (JourneyStatus.active, JourneyStatus.escalated) or not journey.share_location:
        return False
    at = min(captured_at, datetime.now(UTC)).astimezone(UTC)  # a phone's clock may be ahead
    if journey.last_location and datetime.fromisoformat(journey.last_location["recorded_at"]) > at:
        return False
    journey.last_location = {"lat": lat, "lng": lng, "accuracy_m": accuracy_m, "recorded_at": at.isoformat()}
    await db.flush()
    return True


async def stop(db: AsyncSession, journey: Journey) -> None:
    """The traveller turned sharing off: forget the position too."""
    journey.last_location = None
    if journey.share_location:
        journey.share_location = False
        touch(db, journey)
        record(
            db,
            journey,
            "location_sharing_stopped",
            "Location sharing was turned off.",
            provenance=Provenance.user_confirmed,
            actor=Actor.traveller_web,
        )
    await db.flush()


# --- naming the place ---


async def _look_up(place: dict) -> str | None:
    """https://developers.google.com/maps/documentation/geocoding/requests-reverse-geocoding"""
    async with httpx.AsyncClient(timeout=GEOCODE_TIMEOUT_SEC, transport=transport) as client:
        r = await client.get(
            "https://maps.googleapis.com/maps/api/geocode/json",
            params={"latlng": f"{place['lat']},{place['lng']}", "key": settings.geocoding_api_key},
        )
    r.raise_for_status()
    reply = r.json()
    if reply["status"] not in ("OK", "ZERO_RESULTS"):
        raise ValueError(reply["status"])
    parts = [p for result in reply["results"] for p in result["address_components"]]
    exact = ("route",) if place["accuracy_m"] <= ROUGH_M else ()
    for kind in (*exact, "neighborhood", "sublocality", "locality"):
        for p in parts:
            if kind in p["types"] and p["long_name"] != "Unnamed Road":
                return p["long_name"]
    return None


async def named(journey: Journey) -> dict | None:
    """The position with its place name, looked up once and only for an alert. Without a name if that fails."""
    place = journey.last_location
    if not place or "label" in place or not settings.geocoding_api_key:
        return place
    try:
        label = await _look_up(place)
    except (httpx.HTTPError, ValueError) as e:
        log.warning("no place name: %s", type(e).__name__)  # not the message: it holds the position and key
        return place
    found = {**place, "label": label}
    async with SessionLocal() as db, db.begin():  # unless a newer position has arrived meanwhile
        await db.execute(
            update(Journey)
            .where(Journey.id == journey.id, Journey.last_location == place)
            .values(last_location=found)
        )
    return found


def words(place: dict | None, name: str, tz: str, now: datetime) -> str:
    """One honest sentence: never "is at", and always how old."""
    if not place:
        return f"We don't have a location for {name}."
    at = datetime.fromisoformat(place["recorded_at"])
    minutes = int((now - at).total_seconds() // 60)
    old = now - at > FRESH
    ago = f"{minutes} minutes ago" if minutes < 120 else f"{minutes // 60} hours ago"
    label = place.get("label")
    if not label:
        return (
            f"Last known location, {ago}, is on the map."
            if old
            else f"Last known location at {local_time(at, tz)} is on the map."
        )
    if place["accuracy_m"] > ROUGH_M:
        return f"Approximate area{f', {ago}' if old else f' at {local_time(at, tz)}'}: {label}."
    if old:
        return f"Last known location, {ago}: near {label}."
    return f"Last known location: near {label} at {local_time(at, tz)}."
