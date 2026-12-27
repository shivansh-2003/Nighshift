import pytest

from audio.settings.audio import AudioSettings


def test_defaults_match_bot_py():
    s = AudioSettings()
    assert (s.stt_model, s.stt_mode, s.min_turn_silence_ms) == ("assemblyai-stt-3-7-realtime-agent", "balanced", None)
    assert (s.in_rate, s.out_rate) == (16000, 24000)
    assert s.greeting_mode == "llm" and s.greeting_instruction == "Greet the user briefly."


def test_twilio_is_8khz():
    s = AudioSettings.for_call({"call_type": "checkin"})
    assert (s.transport, s.in_rate, s.out_rate) == ("twilio", 8000, 8000)
    with pytest.raises(ValueError):
        AudioSettings(transport="twilio", audio_in_sample_rate=16000)


def test_sos_preset():
    s = AudioSettings.for_call({"call_type": "sos"})
    assert s.silence_is_emergency and s.stt_mode == "min_latency" and s.max_silence_prompts == 1


def test_hesitant_profile():
    s = AudioSettings.for_call({"call_type": "checkin", "speech_profile": "hesitant"})
    assert s.min_turn_silence_ms == 500 and s.stt_mode == "max_accuracy" and s.silence_prompt_after_s == 12
    sos = AudioSettings.for_call({"call_type": "sos", "speech_profile": "hesitant"})
    assert sos.stt_mode == "min_latency" and sos.silence_prompt_after_s == 5 and sos.min_turn_silence_ms == 400


def test_overrides_and_user_fields():
    s = AudioSettings.for_call(
        {
            "call_type": "checkin",
            "user_first_name": "Asha",
            "safe_word": "Pineapple",
            "keyterms": ["Koramangala"],
            "audio": {"silence_prompt_after_s": 10, "backchannels": ["mhm"]},
        },
        call_id="c1",
    )
    assert s.silence_prompt_after_s == 10 and s.backchannels == frozenset({"mhm"})
    assert s.keyterms == ("Koramangala", "Asha")
    assert "pineapple" in s.all_emergency_phrases
    assert "Asha" not in str(s.summary()) and "ineapple" not in str(s.summary())
    assert s.call_id == "c1"


def test_rejects_typos_and_bad_values():
    with pytest.raises(ValueError):
        AudioSettings.for_call({"audio": {"silense_prompt_after_s": 3}})
    with pytest.raises(ValueError):
        AudioSettings.for_call({"call_type": "party"})
    with pytest.raises(ValueError):
        AudioSettings(min_turn_silence_ms=-1)


def test_contact_alert_has_no_emergency_words():
    s = AudioSettings.for_call({"call_purpose": "contact_alert", "safe_word": "pineapple"})
    assert s.all_emergency_phrases == ()


def test_contact_alert_does_not_take_a_person_for_voicemail():
    from audio.logic.emergency import find_phrase

    phrases = AudioSettings.for_call({"call_purpose": "contact_alert"}).voicemail_phrases
    for person in ("she's not available right now", "priya can't come to the phone", "her phone is switched off"):
        assert find_phrase(person, phrases) is None
    assert find_phrase("you've reached priya leave a message after the tone", phrases)
