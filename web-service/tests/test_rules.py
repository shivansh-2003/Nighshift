"""Pure domain rules: schedule, contact matching, missing fields, time parsing, state machine."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import Invalid
from app.domain import schedule
from app.domain.contacts import resolve_contact
from app.domain.journeys import TRANSITIONS, missing_fields
from app.domain.nlu_types import JourneyChange, JourneyDraft
from app.models import CheckIn, CheckInStatus, EmergencyContact, Journey, JourneyDefaults, JourneyStatus
from app.voice.tools import parse_time

T0 = datetime(2026, 12, 12, 16, 0, tzinfo=UTC)
M = timedelta(minutes=1)


def journey(**kw) -> Journey:
    values = dict(
        id=uuid.uuid4(),
        start_at=T0,
        expected_arrival_at=T0 + 60 * M,
        checkin_interval_min=15,
        checkin_count=3,
    )
    return Journey(**(values | kw))


def offsets(checkins: list[CheckIn], status: CheckInStatus = CheckInStatus.pending) -> list[int]:
    return [int((c.due_at - T0) / M) for c in checkins if c.status == status]


def test_initial_schedule_every_interval():
    assert offsets(schedule.plan_initial(journey())) == [15, 30, 45]


def test_initial_schedule_capped_at_arrival_plus_interval():
    j = journey(expected_arrival_at=T0 + 20 * M, checkin_count=5)
    assert offsets(schedule.plan_initial(j)) == [15, 30]


def test_recompute_keeps_resolved_and_restarts_cadence_from_now():
    j = journey()
    checkins = schedule.plan_initial(j)
    checkins[0].status = CheckInStatus.confirmed_safe  # +15 done
    j.expected_arrival_at += 20 * M  # extend by 20 at +20
    new = schedule.recompute(j, checkins, T0 + 20 * M)
    assert offsets(checkins, CheckInStatus.superseded) == [30, 45]
    assert offsets(new) == [35, 50]  # remaining two, from now
    assert [c.seq for c in new] == [4, 5]


def test_recompute_keeps_in_flight_and_overdue():
    j = journey()
    checkins = schedule.plan_initial(j)
    checkins[0].status = CheckInStatus.in_progress
    new = schedule.recompute(j, checkins, T0 + 16 * M)
    assert checkins[0].status == CheckInStatus.in_progress
    assert offsets(new) == [31, 46]  # two remaining, cadence restarts from now


def test_pause_collapses_into_one_checkin_at_window_end():
    j = journey(checkin_interval_min=5, checkin_count=6)
    checkins = schedule.plan_initial(j)  # +5..+30
    new = schedule.pause(j, checkins, T0 + 4 * M, 15)  # until +19
    assert offsets(checkins, CheckInStatus.superseded) == [5, 10, 15]
    assert offsets(new) == [19]


def test_pause_must_end_within_an_hour_of_arrival():
    with pytest.raises(Invalid):
        schedule.pause(journey(), [], T0, 121)


def test_skip_remaining_leaves_resolved_alone():
    checkins = schedule.plan_initial(journey())
    checkins[0].status = CheckInStatus.no_answer
    checkins[1].status = CheckInStatus.claimed
    schedule.skip_remaining(checkins)
    assert [c.status for c in checkins] == [
        CheckInStatus.no_answer,
        CheckInStatus.skipped,
        CheckInStatus.skipped,
    ]


def contact(name: str, relationship: str | None = None, aliases: list[str] | None = None) -> EmergencyContact:
    return EmergencyContact(id=uuid.uuid4(), name=name, relationship=relationship, aliases=aliases or [])


PRIYA, MOM, ARJUN = (
    contact("Priya Sharma", "sister", ["didi"]),
    contact("Meena", "mother", ["mom"]),
    contact("Arjun"),
)


@pytest.mark.parametrize("ref", ["my sister", "Priya", "priya sharma", "didi", "Sister", "Pria"])
def test_resolve_contact_matches(ref):
    assert resolve_contact([PRIYA, MOM, ARJUN], ref) == (PRIYA, [])


def test_resolve_contact_unknown_lists_everyone():
    assert resolve_contact([PRIYA, MOM], "my brother") == (None, [PRIYA, MOM])


def test_resolve_contact_ambiguous_returns_candidates():
    other = contact("Priya Rao", "friend")
    assert resolve_contact([PRIYA, other], "Priya") == (None, [PRIYA, other])


def test_missing_fields_uses_defaults():
    defaults = JourneyDefaults(
        checkin_interval_min=15,
        checkin_count=3,
        retry_attempts=2,
        default_contact_id=None,
        share_location=True,
    )
    draft = JourneyDraft(origin_label="Office", destination_label="Home", expected_duration_min=45)
    assert missing_fields(draft, defaults) == ["escalation_contact_id"]
    assert missing_fields(JourneyDraft(), defaults) == [
        "origin_label",
        "destination_label",
        "expected_duration_min",
        "escalation_contact_id",
    ]


def test_change_params_are_validated_per_type():
    assert JourneyChange(type="extend_eta", params={"minutes": 20}).params == {"minutes": 20}
    with pytest.raises(ValueError):
        JourneyChange(type="extend_eta", params={})
    with pytest.raises(ValueError):
        JourneyChange(type="report_travel_mode", params={"travel_mode": "teleport"})


def test_state_machine_edges():
    S = JourneyStatus
    assert TRANSITIONS[S.draft] == {S.scheduled, S.active}
    assert S.escalated in TRANSITIONS[S.active] and S.escalated not in TRANSITIONS[S.scheduled]
    assert TRANSITIONS[S.escalated] == {S.completed, S.cancelled}
    assert not TRANSITIONS[S.completed] and not TRANSITIONS[S.cancelled]


NOW = datetime(2026, 12, 12, 16, 30, tzinfo=UTC)  # 10:00 PM in Kolkata


@pytest.mark.parametrize(
    ("phrase", "local"),
    [
        ("in 20 minutes", "22:20"),
        ("by 10:30", "22:30"),
        ("10:30 pm", "22:30"),
        ("at 9", "09:00"),
        ("tomorrow 8 am", "08:00"),
        ("9:15 am", "09:15"),
    ],
)
def test_parse_time(phrase, local):
    when = parse_time(phrase, "Asia/Kolkata", NOW)
    assert when is not None and when > NOW and when.strftime("%H:%M") == local


def test_parse_time_rejects_nonsense():
    assert parse_time("whenever the bus comes", "Asia/Kolkata", NOW) is None
