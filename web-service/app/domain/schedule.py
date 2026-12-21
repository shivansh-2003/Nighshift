"""Check-in schedule rules (§4.3). Pure functions over a journey's check-ins: no DB access.

Callers add the returned new CheckIn rows to the session; status changes are made in place.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta

from app.core.errors import Invalid
from app.models import CheckIn, CheckInStatus, Journey

PAUSE_LIMIT_AFTER_ARRIVAL = timedelta(minutes=60)
_DONE = (CheckInStatus.superseded, CheckInStatus.skipped)


def cadence(anchor: datetime, interval_min: int, count: int, arrival: datetime) -> list[datetime]:
    """`count` times every `interval_min` after `anchor`, none later than arrival + one interval."""
    step, cap = timedelta(minutes=interval_min), arrival + timedelta(minutes=interval_min)
    return [t for i in range(1, count + 1) if (t := anchor + i * step) <= cap]


def _new(journey: Journey, start_seq: int, times: list[datetime]) -> list[CheckIn]:
    return [
        CheckIn(journey_id=journey.id, seq=start_seq + i, due_at=t, status=CheckInStatus.pending, attempt=0)
        for i, t in enumerate(times)
    ]


def _next_seq(checkins: Sequence[CheckIn]) -> int:
    return max((c.seq for c in checkins), default=0) + 1


def plan_initial(journey: Journey) -> list[CheckIn]:
    if not (
        journey.start_at
        and journey.expected_arrival_at
        and journey.checkin_interval_min
        and journey.checkin_count
    ):
        raise Invalid("The journey is missing the fields its check-ins are planned from.")
    times = cadence(
        journey.start_at, journey.checkin_interval_min, journey.checkin_count, journey.expected_arrival_at
    )
    return _new(journey, 1, times)


def recompute(journey: Journey, checkins: Sequence[CheckIn], now: datetime) -> list[CheckIn]:
    """After the ETA or interval changes: keep resolved, in-flight and already-due check-ins,
    supersede future pending ones, and regenerate the remaining count from now (or the last
    kept check-in) over the new window. A change from the traveller restarts the cadence."""
    if not (
        journey.start_at
        and journey.expected_arrival_at
        and journey.checkin_interval_min
        and journey.checkin_count
    ):
        raise Invalid("The journey is missing the fields its check-ins are planned from.")
    for c in checkins:
        if c.status == CheckInStatus.pending and c.due_at > now:
            c.status = CheckInStatus.superseded
    kept = [c for c in checkins if c.status not in _DONE]
    remaining = journey.checkin_count - len(kept)
    if remaining <= 0:
        return []
    anchor = max([journey.start_at, now, *(c.due_at for c in kept)])
    times = cadence(anchor, journey.checkin_interval_min, remaining, journey.expected_arrival_at)
    return _new(journey, _next_seq(checkins), times)


def pause(journey: Journey, checkins: Sequence[CheckIn], now: datetime, minutes: int) -> list[CheckIn]:
    """ "Don't call me for N minutes": pending check-ins due inside the window collapse into one
    check-in at the window's end."""
    if not journey.expected_arrival_at:
        raise Invalid("The journey has no arrival time.")
    end = now + timedelta(minutes=minutes)
    if end > journey.expected_arrival_at + PAUSE_LIMIT_AFTER_ARRIVAL:
        raise Invalid("Check-ins can only be paused until an hour after your expected arrival.")
    inside = [c for c in checkins if c.status == CheckInStatus.pending and c.due_at < end]
    if not inside:
        return []
    for c in inside:
        c.status = CheckInStatus.superseded
    return _new(journey, _next_seq(checkins), [end])


def skip_remaining(checkins: Sequence[CheckIn]) -> None:
    """On complete or cancel."""
    for c in checkins:
        if c.status in (CheckInStatus.pending, CheckInStatus.claimed):
            c.status = CheckInStatus.skipped
