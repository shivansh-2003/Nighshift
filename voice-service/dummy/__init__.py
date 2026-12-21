"""Dummy travellers and journeys in the real call-context shape."""

import json
from pathlib import Path

import callcontext

SCENARIOS: dict[str, dict] = json.loads(Path(__file__).with_name("scenarios.json").read_text())


def audioContext(scenario: dict, transport: str = "webrtc") -> dict:
    """What AudioSettings.for_call() reads, for a dummy scenario."""
    extras = scenario["extras"]
    return callcontext.audioContext(
        scenario["callContext"],
        purpose=scenario["purpose"],
        callId=scenario["callContext"]["journey_id"],
        transport=transport,
        speechProfile=extras.get("speechProfile"),
        safeWord=extras.get("safeWord"),
    )
