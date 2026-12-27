"""The interface to the agent layer: callbacks it registers, and the runner that fires them."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from audio.logic.caller import CallerCheck
from audio.logic.emergency import EmergencyMatch
from audio.logic.latency import TurnLatency
from audio.logic.silence import SilenceAction

Hook = Callable[..., Awaitable[None]]


@dataclass
class AudioHooks:
    """Async callbacks the agent layer can register. All optional.

    Hooks run as their own tasks, so a slow hook never stalls audio. Keep them short
    anyway: they run during the call.
    """

    on_call_start: Callable[[], Awaitable[None]] | None = None  # connected, greeting already queued
    on_user_turn: Callable[[str], Awaitable[None]] | None = None  # final text of a user turn
    on_interrupt: Callable[[list[str]], Awaitable[None]] | None = None  # words played before cut-off
    on_emergency: Callable[[EmergencyMatch], Awaitable[None]] | None = None  # fires on the partial
    on_silence: Callable[[SilenceAction], Awaitable[None]] | None = None  # each prompt and the give-up
    on_voicemail: Callable[[CallerCheck], Awaitable[None]] | None = None  # voicemail or wrong person
    on_turn_metrics: Callable[[TurnLatency], Awaitable[None]] | None = None
    on_error: Callable[[str, str], Awaitable[None]] | None = None  # (service, message)
    on_call_end: Callable[[str], Awaitable[None]] | None = None  # reason


class HookRunner:
    """Runs hooks as background tasks and keeps references so they aren't GC'd."""

    def __init__(self, log) -> None:
        self._log = log
        self._tasks: set[asyncio.Task] = set()

    def fire(self, hook: Hook | None, *args: Any) -> None:
        if hook is None:
            return
        try:
            task = asyncio.get_running_loop().create_task(self._run(hook, *args))
        except RuntimeError:  # no loop (unit tests of sync code)
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, hook: Hook, *args: Any) -> None:
        try:
            await hook(*args)
        except Exception:  # a broken hook must never break the call
            self._log.exception(f"[HOOK] {getattr(hook, '__name__', hook)} failed")

    async def drain(self, timeout: float = 2.0) -> None:
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=timeout)
