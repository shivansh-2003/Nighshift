"""Per-turn latency: end of user turn to first token, first audio and playback."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TurnLatency:
    """Milliseconds from the end of the user's turn to each step of the reply."""

    turn_index: int
    first_token_ms: float | None
    first_audio_ms: float | None
    playback_ms: float | None
    interrupted: bool = False

    def as_metrics(self) -> dict[str, float | int | bool | None]:
        """Flat dict, ready for a JSON log line or Langfuse scores/metadata."""
        return {
            "turn_index": self.turn_index,
            "latency.eot_to_first_token_ms": self.first_token_ms,
            "latency.eot_to_first_audio_ms": self.first_audio_ms,
            "latency.eot_to_playback_ms": self.playback_ms,
            "interrupted": self.interrupted,
        }


class LatencyTracker:
    """Records end-of-turn -> first token -> first audio -> playback, once per turn.

    Timestamps are in nanoseconds (Pipecat's ``FramePushed.timestamp``). Each step is
    recorded only the first time after a turn end. :meth:`finish` returns the result
    when playback starts, or when the turn is interrupted before it does.
    """

    STEPS = ("first_token", "first_audio", "playback")

    def __init__(self) -> None:
        self._turn_index = 0
        self._ended_ns: int | None = None
        self._marks: dict[str, float] = {}

    @property
    def waiting(self) -> bool:
        return self._ended_ns is not None

    def turn_ended(self, ts_ns: int) -> None:
        self._turn_index += 1
        self._ended_ns = ts_ns
        self._marks = {}

    def mark(self, step: str, ts_ns: int) -> float | None:
        """Record a step. Returns its latency in ms the first time, else None."""
        if step not in self.STEPS:
            raise ValueError(f"unknown step {step!r}")
        if self._ended_ns is None or step in self._marks:
            return None
        ms = (ts_ns - self._ended_ns) / 1e6
        self._marks[step] = ms
        return ms

    def finish(self, *, interrupted: bool = False) -> TurnLatency | None:
        """Close the current turn's record. Returns None if no turn was open."""
        if self._ended_ns is None:
            return None
        result = TurnLatency(
            turn_index=self._turn_index,
            first_token_ms=self._marks.get("first_token"),
            first_audio_ms=self._marks.get("first_audio"),
            playback_ms=self._marks.get("playback"),
            interrupted=interrupted,
        )
        self._ended_ns = None
        self._marks = {}
        return result
