"""NightShift voice service: audio processing layer (English only).

settings/   AudioSettings, presets, word lists       (no Pipecat)
logic/      pure decisions: emergency, silence, ...  (no Pipecat)
pipeline/   the Pipecat processors and the layer     (import audio.pipeline)
"""

from audio.logic.caller import CallerCheck
from audio.logic.decision import Decision
from audio.logic.emergency import EmergencyMatch
from audio.logic.latency import TurnLatency
from audio.logic.silence import SilenceAction, SilenceMonitor, SilenceOutcome
from audio.settings import AudioSettings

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
