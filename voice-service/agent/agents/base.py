"""What the four agents share: speaking, one checked model call per turn, and ending the call."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import SystemMessage
from langgraph.graph import END
from langgraph.runtime import Runtime
from langgraph.types import Command
from loguru import logger

from agent.safety import SafetyFilter
from agent.scripts import Scripts
from agent.state import CallContext, CallState, Result
from agent.tools import holdSeconds

# Retries included. After this the scripted fallback speaks, so a stuck model is never dead air.
FIRST_SENTENCE_S = 4.0


@dataclass
class Reply:
    text: str = ""
    calls: dict[str, dict[str, Any]] = field(default_factory=dict)  # tool name -> args


class Turn:
    """One node run: the state, this moment's scripts, and the only way out to the caller."""

    lines = Scripts

    def __init__(self, state: CallState, runtime: Runtime[CallContext]) -> None:
        self.state = state
        self.facts = runtime.context.facts
        self.model = runtime.context.model
        self.scripts = self.lines(self.facts, runtime.context.now)
        self.write = runtime.stream_writer
        self.text: str = state["event"].get("text", "")

    def say(self, text: str) -> None:
        if text:
            self.write({"say": text.rstrip() + " "})

    def effect(self, kind: str, summary: str = "", **data: Any) -> None:
        self.write({"effect": {"kind": kind, "summary": summary, "data": data}})

    def isQuestion(self) -> bool:
        """ "Can you call her?" must never be logged as "I'll call her"."""
        return self.text.rstrip().endswith("?")

    async def ask(self, prompt: str, tools: list[dict]) -> Reply:
        """The single model call of a turn. Speech streams out sentence by sentence, checked."""
        check, reply, message = SafetyFilter(self.scripts), Reply(), None
        history = self.state["event"].get("history") or [{"role": "user", "content": self.text}]
        try:
            async with asyncio.timeout(FIRST_SENTENCE_S) as deadline:
                async for chunk in self.model.bind_tools(tools).astream([SystemMessage(prompt), *history]):
                    message = chunk if message is None else message + chunk
                    for sentence in check.feed(chunk.text):
                        deadline.reschedule(None)  # already talking: only the network timeout applies now
                        reply.text += sentence
                        self.say(sentence)
        except Exception as error:  # a model failure must never become silence on a safety call
            logger.warning(f"[AGENT] model call failed: {type(error).__name__}: {error}")
        for sentence in check.flush():
            reply.text += sentence
            self.say(sentence)
        allowed = {t["function"]["name"] for t in tools}
        reply.calls = {c["name"]: c["args"] for c in (message.tool_calls if message else []) if c["name"] in allowed}
        return reply

    # ----- moves -----

    def stay(self, **update: Any) -> Command:
        return Command(update=update, goto=END)

    def handOff(self, phase: str, *, entering: bool = True, **update: Any) -> Command:
        return Command(update={"phase": phase, "entering": entering, "turns": 0, **update}, goto=phase)

    def hold(self, args: dict[str, Any], **update: Any) -> Command:
        self.say(self.scripts.holding())
        self.write({"hold": holdSeconds(args)})
        return self.stay(**update)

    def end(self, line: str, result: Result, **update: Any) -> Command:
        """Last words, played in full even if the contact talks over them, then hang up."""
        self.write({"say": line, "final": True})
        self.write({"end": result})
        return self.stay(ended=result, **update)
