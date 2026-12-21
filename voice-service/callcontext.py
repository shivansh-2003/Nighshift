"""The one place that turns a call-context (GET /journeys/{id}/call-context) into the audio layer's input."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def audioContext(
    callContext: Mapping[str, Any],
    *,
    purpose: str,
    callId: str,
    transport: str = "webrtc",
    speechProfile: str | None = None,
    safeWord: str | None = None,
) -> dict[str, Any]:
    """What AudioSettings.for_call() reads. Speech profile and safe word aren't in call-context yet."""
    traveller = callContext["traveller"]["name"].split()[0]
    contact = callContext["escalation_contact"]["name"].split()[0]
    heard = [contact, traveller, callContext.get("origin_label"), callContext.get("destination_label")]
    return {
        "call_purpose": purpose,
        "call_id": callId,
        "user_first_name": traveller,
        "speech_profile": speechProfile,
        "safe_word": safeWord,
        # Bias speech recognition towards the names this call is likely to contain.
        "keyterms": [term for term in heard if term],
        "audio": {"transport": transport},
    }
