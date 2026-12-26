"""The check-in graph: ask until the answer is clear. Fixed lines and word rules only, so no model and no waiting for one."""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command

from agent.agents.base import Turn
from agent.checkin.answers import ASKING, HOLD_ON, Question, questionHeard, someoneElse, wordsSay
from agent.checkin.scripts import CheckInScripts
from agent.state import CallContext
from audio.logic.text import normalize

MAX_TRIES = 4  # answers that settle nothing, side questions included


class CheckInState(TypedDict, total=False):
    event: dict[str, Any]
    asked: Question | None  # the last question they heard
    tries: int
    alarmed: bool  # danger words raised it, and they haven't clearly taken it back
    ended: str | None  # the check-in outcome, set when the bot ends the call


class CheckInTurn(Turn):
    lines = CheckInScripts


def ask(state: CheckInState, runtime: Runtime[CallContext]) -> Command:
    turn, event = CheckInTurn(state, runtime), state["event"]
    # Nothing heard since they last spoke: what they heard before still counts.
    asked = questionHeard(event["heard"]) if event.get("heard") else state.get("asked")
    tries = state.get("tries", 0) + 1

    words, checked, said = wordsSay(turn.text, asked), asked == "help", normalize(turn.text)
    alarm = words == "worry" or event["emergency"] or state.get("alarmed", False)
    if words == "help" or (alarm and checked and words != "safe"):
        return turn.end(turn.scripts.help(), "help_requested")
    if words == "safe" and (checked or not alarm):
        return turn.end(turn.scripts.safe(), "confirmed_safe")
    if tries >= MAX_TRIES:
        return turn.end(*((turn.scripts.help(), "help_requested") if alarm else (turn.scripts.unsure(), "uncertain")))
    if alarm:
        turn.say(turn.scripts.askHelp())
    elif someoneElse(turn.text, turn.facts.travellerName):
        turn.say(turn.scripts.putTravellerOn())
    elif HOLD_ON.search(said):
        return turn.hold({}, asked=asked, tries=tries)
    elif ASKING.search(said):
        turn.say(turn.scripts.whoIsThis())
    else:
        turn.say(turn.scripts.askAgain())
    return turn.stay(asked=asked, tries=tries, alarmed=alarm)


def events(state: CheckInState, runtime: Runtime[CallContext]) -> Command:
    """Silence needs nothing: the audio layer asks "Are you there?" and hangs up by itself."""
    turn, kind = CheckInTurn(state, runtime), state["event"]["kind"]
    if kind == "journey_update" and turn.facts.resolution and not state.get("ended"):
        return turn.end(turn.scripts.closed(), "uncertain")
    if kind == "call_ended":
        result = resultOf(state)
        turn.effect("checkin_result", f"Check-in call: {result.replace('_', ' ')}.", result=result)
    return turn.stay()


def resultOf(state: CheckInState) -> str:
    reason = state["event"].get("reason") or ""
    if state.get("ended"):
        return state["ended"]
    if state["event"]["emergency"] or state.get("alarmed"):  # the call was over before we could check
        return "help_requested"
    if reason == "voicemail":
        return "no_answer"
    return "failed" if reason.startswith("audio_failure") else "uncertain"


def route(state: CheckInState) -> str:
    return "ask" if state["event"]["kind"] == "user_turn" and not state.get("ended") else "events"


def buildCheckInGraph():
    graph = StateGraph(CheckInState, context_schema=CallContext)
    graph.add_node("ask", ask)
    graph.add_node("events", events)
    graph.add_conditional_edges(START, route, ["ask", "events"])
    return graph.compile(checkpointer=InMemorySaver())
