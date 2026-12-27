"""Live call state the agent may read."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from audio.logic.caller import CallerCheck
from audio.logic.emergency import EmergencyMatch
from audio.logic.latency import TurnLatency


@dataclass
class AudioState:
    """Live state the agent may read at any time. Written only by the audio layer."""

    bot_speaking: bool = False
    user_turn_open: bool = False
    user_has_spoken: bool = False
    current_bot_words: list[str] = field(default_factory=list)  # being played now
    last_played_words: list[str] = field(default_factory=list)  # last bot turn, as heard
    last_bot_interrupted: bool = False
    emergency: EmergencyMatch | None = None  # first emergency heard; None = no emergency
    emergency_events: list[EmergencyMatch] = field(default_factory=list)
    caller_check: CallerCheck | None = None
    answered_by: str = "unknown"
    call_started_at: float = field(default_factory=time.monotonic)
    end_reason: str | None = None
    last_turn_latency: TurnLatency | None = None

    @property
    def emergency_flag(self) -> bool:
        return self.emergency is not None

    def seconds_since_start(self) -> float:
        return time.monotonic() - self.call_started_at
