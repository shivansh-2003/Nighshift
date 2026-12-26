"""The Pipecat side: sits in the pipeline's LLM slot and runs the graph once per input.

call.py puts it together with the audio layer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import fields
from datetime import UTC, datetime
from typing import Any

from langchain_openai import ChatOpenAI
from pipecat.frames.frames import (
    Frame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    TTSSpeakFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import LLMService
from pipecat.services.settings import LLMSettings

from agent.facts import IncidentFacts
from agent.frames import AgentEventFrame
from agent.graph import buildGraph
from agent.scripts import Scripts
from agent.state import CallContext
from audio.pipeline.layer import AudioProcessing

MODEL = "gpt-6-luna"
HISTORY = 12  # messages the model sees
EFFECTS_TIMEOUT_S = 8.0

Effect = dict[str, Any]


def defaultModel() -> ChatOpenAI:
    """Short timeout and one retry: on a call, a late answer is worse than "could you say it again?".

    store=False keeps the conversation off the provider's servers. It also matters for speed: measured
    p50 per turn was 1.6 s with storing, 1.1 s on Chat Completions, 0.6 s like this.
    """
    return ChatOpenAI(
        model=MODEL, reasoning_effort="none", use_responses_api=True, store=False, timeout=2.5, max_retries=1
    )


class LangGraphLLMService(LLMService):
    def __init__(
        self,
        *,
        facts: IncidentFacts,
        audio: AudioProcessing,
        model: Any = None,  # not needed by a graph that only speaks fixed lines
        onEffect: Callable[[Effect], Awaitable[None]] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        graph: Any = None,  # the contact alert if left out
        **kwargs: Any,
    ) -> None:
        # The graph owns the model and its settings; Pipecat only wants every field filled in.
        unused = {f.name: None for f in fields(LLMSettings) if f.name not in ("extra", "extensions")}
        super().__init__(settings=LLMSettings(**{**unused, "model": MODEL}), **kwargs)
        self.facts = facts
        self.audio = audio
        self.model = model
        self.onEffect = onEffect
        self.clock = clock
        self.graph = graph or buildGraph()
        self.config = {"configurable": {"thread_id": audio.settings.call_id or "call"}, "recursion_limit": 10}
        self.context: LLMContext | None = None
        self.worker: Any = None
        self.effects: set[asyncio.Task] = set()
        self.finished = False

    def attach(self, worker: Any) -> None:
        """Call after audio.attach(). Hooks already set on the audio layer still run."""
        self.worker = worker
        hooks = self.audio.hooks
        startedBefore, silenceBefore = hooks.on_call_start, hooks.on_silence

        async def onCallStart() -> None:
            await worker.queue_frame(AgentEventFrame({"kind": "call_started"}))
            if startedBefore:
                await startedBefore()

        async def onSilence(action: Any) -> None:
            if action.kind == "prompt":  # on give_up the audio layer hangs up, and cleanup() reports the result
                await worker.queue_frame(AgentEventFrame({"kind": "silence"}))
            if silenceBefore:
                await silenceBefore(action)

        hooks.on_call_start, hooks.on_silence = onCallStart, onSilence

    async def updateJourney(self, facts: IncidentFacts) -> None:
        """The journey changed during the call: rebuilt facts from a fresh call-context."""
        moved = facts.location is not None and facts.location != self.facts.location
        self.facts = facts
        await self.worker.queue_frame(AgentEventFrame({"kind": "journey_update", "moved": moved}))

    # ----- frames in -----

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            if not frame.speculation:  # an early guess at the end of the turn: no tools may run for it
                await self.respond(self.turnEvent(frame.context))
        elif isinstance(frame, AgentEventFrame):
            if frame.event["kind"] == "journey_update" and self.facts.resolution and self.audio.state.bot_speaking:
                await self.broadcast_interruption()  # good news doesn't wait for the briefing to finish
            await self.respond(frame.event)
        else:
            await self.push_frame(frame, direction)

    def turnEvent(self, context: LLMContext) -> dict[str, Any]:
        """The contact's words, and the conversation as they heard it: the aggregator saves only played words."""
        self.context = context
        history = self.conversation()
        asked = [i for i, m in enumerate(history) if m["role"] == "user"]
        last = asked[-1] if asked else len(history)
        previous = asked[-2] if len(asked) > 1 else -1
        heard = " ".join(m["content"] for m in history[previous + 1 : last])
        recent = [dict(m) for m in history[-HISTORY:]]
        if self.audio.state.last_bot_interrupted:
            cut = next((m for m in reversed(recent) if m["role"] == "assistant"), None)
            if cut:
                cut["content"] += " [interrupted]"
        return {
            "kind": "user_turn",
            "text": history[last]["content"] if asked else "",
            "heard": heard,
            "history": recent,
            "emergency": self.audio.state.emergency_flag,  # set by danger words, for the rest of the call
        }

    def conversation(self) -> list[dict[str, str]]:
        messages = self.context.messages if self.context else []
        return [
            {"role": m["role"], "content": m["content"]}
            for m in messages
            if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
        ]

    # ----- one graph run -----

    async def stream(self, event: dict[str, Any]):
        context = CallContext(facts=self.facts, model=self.model, now=self.clock())
        async for chunk in self.graph.astream(
            {"event": event}, self.config, context=context, stream_mode="custom", durability="sync"
        ):
            yield chunk

    async def respond(self, event: dict[str, Any]) -> None:
        opened = spoke = False
        await self.start_processing_metrics()
        try:
            async for chunk in self.stream(event):
                if "say" in chunk:
                    spoke = True
                if chunk.get("final"):
                    if opened:
                        opened = False
                        await self.push_frame(LLMFullResponseEndFrame())
                    last = TTSSpeakFrame(chunk["say"])
                    last.interruptible = False
                    await self.push_frame(last)
                elif "say" in chunk:
                    if not opened:
                        opened = True
                        await self.push_frame(LLMFullResponseStartFrame())
                    await self._push_llm_text(chunk["say"])
                elif "hold" in chunk:
                    self.audio.pause_silence(chunk["hold"])
                elif "end" in chunk:
                    await self.audio.end_call(reason=chunk["end"], goodbye=False)
                elif "effect" in chunk:
                    self.runEffect(chunk["effect"])
        except Exception as error:
            await self.push_error(error_msg=f"agent run failed: {error}", exception=error)
            if not spoke and event["kind"] == "user_turn":
                await self.push_frame(TTSSpeakFrame(Scripts(self.facts, self.clock()).sayAgain()))
        finally:
            await self.stop_processing_metrics()
            if opened:
                await self.push_frame(LLMFullResponseEndFrame())

    # ----- side effects -----

    def runEffect(self, effect: Effect) -> None:
        """In its own task, so an interruption that cancels the run can't lose half a write."""
        if self.onEffect:
            task = asyncio.create_task(self.guarded(effect))
            self.effects.add(task)
            task.add_done_callback(self.effects.discard)

    async def guarded(self, effect: Effect) -> None:
        try:
            await self.onEffect(effect)
        except Exception as error:
            self.audio.log.error(f"[AGENT] effect {effect['kind']} failed: {type(error).__name__}: {error}")

    async def cleanup(self) -> None:
        """However the call ended, report its result once. Frames queued after the end are never processed,
        so this doesn't go through the pipeline."""
        await super().cleanup()
        if self.finished:
            return
        self.finished = True
        state, history = self.audio.state, self.conversation()
        asked = [i for i, m in enumerate(history) if m["role"] == "user"]
        after = [m["content"] for m in history[asked[-1] + 1 if asked else 0 :]]
        heard = " ".join([*after, *state.last_played_words, *state.current_bot_words])
        event = {"kind": "call_ended", "reason": state.end_reason, "heard": heard, "emergency": state.emergency_flag}
        try:
            async for chunk in self.stream(event):
                if "effect" in chunk:
                    self.runEffect(chunk["effect"])
        except Exception as error:
            self.audio.log.error(f"[AGENT] could not work out the call result: {type(error).__name__}: {error}")
        if self.effects:
            await asyncio.wait(set(self.effects), timeout=EFFECTS_TIMEOUT_S)
