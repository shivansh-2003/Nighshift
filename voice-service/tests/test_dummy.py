import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio import AudioSettings  # noqa: E402
from dummy import SCENARIOS, audioContext  # noqa: E402


def testEveryScenarioBuildsAudioSettings():
    for name, scenario in SCENARIOS.items():
        settings = AudioSettings.for_call(audioContext(scenario))
        assert settings.call_purpose == scenario["purpose"], name
        assert settings.in_rate == 16000, name  # browser, whatever the purpose preset says
        assert scenario["callContext"]["traveller"]["name"].split()[0] in settings.keyterms


def testScenarioDifferencesReachTheAudioLayer():
    built = {name: AudioSettings.for_call(audioContext(s)) for name, s in SCENARIOS.items()}
    assert "pineapple" in built["sos"].all_emergency_phrases and built["sos"].silence_is_emergency
    assert built["hesitant"].min_turn_silence_ms > built["checkin"].min_turn_silence_ms


def testAsIfNowMovesTheWholeStoryToTheLastFewMinutes():
    from datetime import UTC, datetime, timedelta

    from dummy import asIfNow

    now = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)
    original = SCENARIOS["contactAlert"]
    moved = asIfNow(original, now)
    context = moved["callContext"]
    escalated = datetime.fromisoformat(context["recent_events"][-1]["occurred_at"])
    missed = datetime.fromisoformat(context["checkins"][-1]["due_at"])
    assert now - timedelta(minutes=2) <= escalated < now
    assert escalated - missed == timedelta(minutes=10)  # the gaps between events are kept
    assert datetime.fromisoformat(context["expected_arrival_at"]) > now  # still on the way
    assert original["callContext"]["recent_events"][-1]["occurred_at"].startswith("2026-12-21")  # not mutated


def testAsIfNowMakesTheOpenCheckInDueAMinuteAgoWithTheLastSafeOneBeforeIt():
    from datetime import UTC, datetime, timedelta

    from dummy import asIfNow

    now = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)
    context = asIfNow(SCENARIOS["checkin"], now)["callContext"]
    assert datetime.fromisoformat(context["checkins"][-1]["due_at"]) == now - timedelta(minutes=1)
    assert datetime.fromisoformat(context["last_confirmed_checkin_at"]) < now
