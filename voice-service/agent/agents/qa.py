"""Answers questions from the facts only, then gets one clear action."""

from __future__ import annotations

import re
from typing import Any

from langgraph.runtime import Runtime
from langgraph.types import Command

from agent.agents.base import Reply, Turn
from agent.prompts import questionsPrompt
from agent.state import CallContext, CallState
from agent.tools import (
    ACTIONS,
    FINISH_QUESTIONS,
    HOLD,
    NEXT_CONTACT,
    RECORD_ACTION,
    REPEAT_BRIEFING,
    oneOf,
)

UNKNOWN = re.compile(r"\bI (?:don['’]t|do not) (?:know|have)\b", re.I)
# "Did you try her brother?" is not "try her brother".
ASKED_ABOUT_PAST = re.compile(r"\s*(?:did|have|has)\b", re.I)


class QaAgent:
    def toolsFor(self, turn: Turn) -> list[dict]:
        tools = [REPEAT_BRIEFING, HOLD]
        if not ASKED_ABOUT_PAST.match(turn.text):
            tools.append(NEXT_CONTACT)
        return tools if turn.isQuestion() else [*tools, RECORD_ACTION, FINISH_QUESTIONS]

    async def __call__(self, state: CallState, runtime: Runtime[CallContext]) -> Command:
        turn = Turn(state, runtime)
        asked = state.get("actionAsked", False)
        reply = await turn.ask(questionsPrompt(turn.scripts, actionAsked=asked, midBriefing=False), self.toolsFor(turn))
        moved, update = self.act(turn, reply)
        if moved:
            return moved
        if "finish_questions" in reply.calls and asked:
            return turn.handOff("closing", **update)
        if not reply.text and not reply.calls:
            turn.say(turn.scripts.sayAgain())
        elif not asked:
            turn.say(turn.scripts.actionQuestion())
            update["actionAsked"] = True
        return turn.stay(**update)

    def act(self, turn: Turn, reply: Reply) -> tuple[Command | None, dict[str, Any]]:
        """Carry out the tool calls: a Command if the call moves on, else what to add to the state."""
        calls, update = reply.calls, {}
        if "record_contact_action" in calls:
            args = calls["record_contact_action"]
            action = oneOf(args.get("action"), ACTIONS, "other")
            return turn.handOff("closing", action=action, actionDetail=str(args.get("detail") or "")[:200]), {}
        if "request_next_contact" in calls:
            detail = str(calls["request_next_contact"].get("detail") or "")[:200]
            return turn.end(turn.scripts.nextContact(), "declined", actionDetail=detail), {}
        if "repeat_briefing" in calls:
            return turn.handOff("briefing", repeats=turn.state.get("repeats", 0) + 1), {}
        if "hold" in calls:
            return turn.hold(calls["hold"]), {}
        if UNKNOWN.search(reply.text):
            update["unanswered"] = [*turn.state.get("unanswered", []), turn.text[:200]]
        return None, update
