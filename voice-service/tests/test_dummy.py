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
