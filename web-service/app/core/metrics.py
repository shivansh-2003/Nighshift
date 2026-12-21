"""Process-local counters and timestamps for /metrics and /readyz. ponytail: per instance, not shared;
the gauges that matter (outbox lag) are read from Postgres, so they are global."""

import time
from collections import Counter

counters: Counter[str] = Counter()
started = time.time()
lastTick: float | None = None


def inc(name: str, amount: int = 1) -> None:
    counters[name] += amount


def tickDone() -> None:
    global lastTick
    lastTick = time.time()


def tickAge() -> float | None:
    return None if lastTick is None else time.time() - lastTick
