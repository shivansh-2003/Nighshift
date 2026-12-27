"""Events that aren't speech, sent through the pipeline so they run in order with it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pipecat.frames.frames import ControlFrame


@dataclass
class AgentEventFrame(ControlFrame):
    """`event["kind"]` is call_started, silence or journey_update. An interruption never drops it."""

    event: dict[str, Any] = field(default_factory=dict)
    interruptible: bool = field(default=False, init=False)
