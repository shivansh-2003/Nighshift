"""Dummy travellers and journeys in the real call-context shape."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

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


def asIfNow(scenario: dict, now: datetime) -> dict:
    """A copy with every time moved by the same amount, so the latest event happened a minute ago.

    Without it the bot would say a check-in was missed two days ago and the arrival time has long passed.
    """
    context = scenario["callContext"]
    latest = max([e["occurred_at"] for e in context["recent_events"]] + [c["due_at"] for c in context["checkins"]])
    shift = now - timedelta(minutes=1) - datetime.fromisoformat(latest)

    def move(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: move(item) for key, item in value.items()}
        if isinstance(value, list):
            return [move(item) for item in value]
        if isinstance(value, str) and value[:4].isdigit() and "T" in value:
            return (datetime.fromisoformat(value) + shift).isoformat()
        return value

    return move(scenario)
