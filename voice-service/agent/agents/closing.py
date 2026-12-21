"""Recaps in one line, checks for one more thing, says goodbye."""

from __future__ import annotations

import re

from langgraph.runtime import Runtime
from langgraph.types import Command

from agent.agents.base import Turn
from agent.prompts import closingPrompt
from agent.state import CallContext, CallState
from agent.tools import ACTIONS, COMMITMENTS, END_CALL, NEXT_CONTACT, RECORD_ACTION, REOPEN_QUESTIONS, oneOf

MAX_REOPENED = 2
TAKEN_BACK = re.compile(r"\b(?:can['’]t|cannot|won['’]t|unable|not able)\b", re.I)


class ClosingAgent:
    def toolsFor(self, turn: Turn) -> list[dict]:
        tools = [END_CALL, REOPEN_QUESTIONS, NEXT_CONTACT]
        return tools if turn.isQuestion() else [*tools, RECORD_ACTION]

    async def __call__(self, state: CallState, runtime: Runtime[CallContext]) -> Command:
        turn = Turn(state, runtime)
        if state.get("entering"):
            turn.say(turn.scripts.recap(state.get("action")))
            return turn.stay()

        reply = await turn.ask(closingPrompt(turn.scripts, state.get("action")), self.toolsFor(turn))
        if "request_next_contact" in reply.calls:
            detail = str(reply.calls["request_next_contact"].get("detail") or "")[:200]
            return turn.end(turn.scripts.nextContact(), "declined", action=None, actionDetail=detail)
        if "record_contact_action" in reply.calls:
            action = oneOf(reply.calls["record_contact_action"].get("action"), ACTIONS, "other")
            turn.say(turn.scripts.recap(action))
            return turn.stay(
                action=action, actionDetail=str(reply.calls["record_contact_action"].get("detail") or "")[:200]
            )
        if "reopen_questions" in reply.calls:
            reopened = state.get("reopened", 0) + 1
            if reopened > MAX_REOPENED:
                return self.finish(turn, turn.scripts.reopenLimit())
            return turn.handOff("qa", entering=False, reopened=reopened)
        if reply.text and "end_call" not in reply.calls:
            return turn.stay()
        return self.finish(turn, turn.scripts.goodbye())

    @staticmethod
    def finish(turn: Turn, line: str) -> Command:
        """ "I can't do it after all, bye" is not a commitment, whatever was recorded before."""
        committed = turn.state.get("action") in COMMITMENTS and not TAKEN_BACK.search(turn.text)
        return turn.end(line, "committed" if committed else "acknowledged_no_action")
