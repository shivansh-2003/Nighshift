"""Per call purpose and per speech style values. Starting points to tune on real calls."""

from __future__ import annotations

from typing import Any

from audio.settings.words import MACHINE_ONLY_VOICEMAIL_PHRASES

# Per call purpose. Values here are starting points to tune on real calls.
PURPOSE_PRESETS: dict[str, dict[str, Any]] = {
    "browser_test": {},
    "checkin": {
        "transport": "twilio",
        "min_turn_silence_ms": 300,
        "silence_prompt_after_s": 8.0,
        "max_silence_prompts": 2,
        "greeting_mode": "fixed",
        "greeting_text": "Hi, it's NightShift, checking in on your journey. Are you okay?",
        "max_call_duration_s": 300.0,
    },
    "sos": {
        "transport": "twilio",
        "stt_mode": "min_latency",
        "min_turn_silence_ms": 200,
        "silence_prompt_after_s": 5.0,
        "max_silence_prompts": 1,
        "silence_is_emergency": True,
        "greeting_mode": "fixed",
        "greeting_text": "This is NightShift. I'm here. Are you safe right now?",
        "max_call_duration_s": 900.0,
    },
    "contact_alert": {
        "transport": "twilio",
        "min_turn_silence_ms": 300,
        "silence_prompt_after_s": 6.0,
        "max_silence_prompts": 1,
        "greeting_mode": "fixed",
        "greeting_text": "Hello, this is NightShift, calling with an urgent safety alert.",
        "max_call_duration_s": 300.0,
        # The contact asking "is she in danger?" is not the traveller calling for help.
        "emergency_phrases": (),
        "voicemail_phrases": MACHINE_ONLY_VOICEMAIL_PHRASES,
    },
}


# Per speech style of the user, saved on their profile.
SPEECH_PROFILE_PRESETS: dict[str, dict[str, Any]] = {
    "normal": {},
    # Slow, hesitant or stressed speakers: wait longer before taking the turn.
    "hesitant": {
        "min_turn_silence_ms": 500,
        "stt_mode": "max_accuracy",
        "silence_prompt_after_s": 12.0,
    },
}
