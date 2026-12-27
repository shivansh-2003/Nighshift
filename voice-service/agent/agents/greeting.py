"""Finds out if this is the right person. Its prompt holds no alert details, so it can't leak any."""

from __future__ import annotations

from langgraph.runtime import Runtime
from langgraph.types import Command

from agent.agents.base import Turn
from agent.identity import whoIsSpeaking
from agent.prompts import greetingPrompt
from agent.state import CallContext, CallState
from agent.tools import CONFIRM_CONTACT, CONFIRM_METHODS, DEFAULT_HOLD_S, FAILURES, HOLD, MARK_FAILED, oneOf

MAX_TURNS = 6  # then stop, unless this turn is the one that confirms


class GreetingAgent:
    tools = [CONFIRM_CONTACT, MARK_FAILED, HOLD]

    async def __call__(self, state: CallState, runtime: Runtime[CallContext]) -> Command:
        turn = Turn(state, runtime)
        speaker = whoIsSpeaking(turn.text, turn.facts)
        reply = await turn.ask(greetingPrompt(turn.scripts), self.tools)
        confirmed = speaker == "contact" or (speaker == "yes" and state.get("questionHeard", False))
        if "confirm_contact" in reply.calls and confirmed:
            method = oneOf(reply.calls["confirm_contact"].get("method"), CONFIRM_METHODS, "name")
            turn.say(turn.scripts.confirmed())
            turn.effect("contact_confirmed", f"{turn.facts.contactFullName} answered the alert call.", method=method)
            return turn.handOff("briefing", confirmMethod=method)

        turns = state.get("turns", 0)
        if "mark_failed" in reply.calls:
            reason = oneOf(reply.calls["mark_failed"].get("reason"), FAILURES, "not_available")
            if turns >= 2 or reason in ("wrong_person", "declined"):  # one unclear answer is no reason to give up
                return turn.end(turn.scripts.exitLine(reason), FAILURES[reason])
        if "hold" in reply.calls:  # whoever speaks next may be someone new: start over
            return turn.hold(reply.calls["hold"], questionHeard=False, turns=0)
        if turns > MAX_TURNS:
            return turn.end(turn.scripts.exitLine("bad_audio"), "not_available")
        if speaker == "someone_else" or "mark_failed" in reply.calls:
            if not reply.text:
                turn.say(turn.scripts.putThemOn())
            turn.write({"hold": DEFAULT_HOLD_S})  # time to walk the phone over
        elif not reply.text:
            turn.say(turn.scripts.identityQuestion())
        return turn.stay()
