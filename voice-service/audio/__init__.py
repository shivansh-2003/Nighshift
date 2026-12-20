"""NightShift voice service: audio processing layer (English only)."""

from .audio_settings import AudioSettings
from .classifiers import (
    CallerCheck,
    Decision,
    EmergencyMatch,
    SilenceAction,
    SilenceMonitor,
    SilenceOutcome,
    TurnLatency,
)

__all__ = [
    "AudioSettings",
    "CallerCheck",
    "Decision",
    "EmergencyMatch",
    "SilenceAction",
    "SilenceMonitor",
    "SilenceOutcome",
    "TurnLatency",
]
# AudioProcessing needs Pipecat; import it explicitly:
#   from audio.audio_processing import AudioProcessing, AudioHooks
