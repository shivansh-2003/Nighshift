"""The in-call graph: a router and an events node with no model, and one node per agent.

One run per input. Nodes speak and act only through the stream writer:

    {"say": text}                  speak it; with "final": True it can't be talked over
    {"hold": seconds}              no "are you there?" for this long
    {"end": result}                hang up after what was said
    {"effect": {kind, ...}}        a side effect for the write-back, as data
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command

from agent.agents import BriefingAgent, ClosingAgent, GreetingAgent, QaAgent
from agent.agents.base import Turn
from agent.facts import IncidentFacts
from agent.identity import justAsked, whoIsSpeaking
from agent.scripts import Scripts
from agent.state import CallContext, CallState, Result
from agent.tools import COMMITMENTS
from audio.logic.text import words

# Turns one phase may take before the call moves on. The greeting agent counts its own.
TURN_CAPS = {"briefing": 6, "qa": 12, "closing": 3}


def compact(text: str) -> str:
    """Letters and digits only, so TTS word spacing ("10 : 15 PM") can't break a comparison."""
    return "".join(words(text))


class Router:
    """Works out what the contact heard, then picks the node. Never speaks, never calls the model."""

    def __call__(self, state: CallState, runtime: Runtime[CallContext]) -> Command:
        event, phase = state["event"], state.get("phase", "greeting")
        update: dict[str, Any] = {"phase": phase, "entering": False}
        if "heard" in event:  # a silence or journey event says nothing about what was heard
            update |= {"sent": [], **self.heard(state, runtime.context.facts, runtime.context.now)}
        if event["kind"] != "user_turn":
            silent = state.get("ended") and event["kind"] != "call_ended"
            return Command(update=update, goto=END if silent else "events")
        update["lastSaid"] = event.get("text", "")[:200]
        if state.get("ended"):
            return Command(update=update, goto=END)
        update["turns"] = state.get("turns", 0) + 1
        if update["turns"] <= TURN_CAPS.get(phase, update["turns"]):
            return Command(update=update, goto=phase)
        if phase == "closing":
            return Command(update={**update, "event": {**event, "kind": "capped"}}, goto="events")
        following = {"briefing": "qa", "qa": "closing"}[phase]
        return Command(update={**update, "phase": following, "turns": 1, "entering": phase == "qa"}, goto=following)

    def heard(self, state: CallState, facts: IncidentFacts, now: datetime) -> dict[str, Any]:
        """Move the briefing cursor past every segment that was played in full, and check the questions were heard."""
        heard = compact(state["event"].get("heard", ""))
        update: dict[str, Any] = {}
        if whoIsSpeaking(state["event"].get("text", ""), facts) == "someone_else":
            update["questionHeard"] = False  # the next "yes" may come from a different person
        elif heard:  # empty when they spoke twice in a row: what they heard before still counts
            update["questionHeard"] = justAsked(state["event"]["heard"], facts)
        if state.get("actionAsked") and not state.get("actionHeard"):
            # The first sentence is the question; "Or should I try someone else?" may be talked over.
            question = Scripts(facts, now).actionQuestion().partition("?")[0]
            update["actionAsked"] = update["actionHeard"] = compact(question) in heard
        remaining = list(state.get("remaining", []))
        for key, text in state.get("sent", []):
            if compact(text) not in heard:
                break
            if key in remaining:
                remaining.remove(key)
            if key in ("where", "done", "handover"):  # got as far as the location
                update["briefed"] = True
        if "remaining" in state:
            update["remaining"] = remaining
        return update


class Events:
    """Everything that isn't the contact speaking. Fixed lines only."""

    def __call__(self, state: CallState, runtime: Runtime[CallContext]) -> Command:
        turn = Turn(state, runtime)
        return getattr(
            self,
            {
                "call_started": "started",
                "silence": "silence",
                "journey_update": "journeyUpdate",
                "capped": "capped",
                "call_ended": "callEnded",
            }[state["event"]["kind"]],
        )(turn)

    def started(self, turn: Turn) -> Command:
        if turn.state["phase"] == "greeting":
            turn.say(turn.scripts.identityQuestion())
        return turn.stay()

    def silence(self, turn: Turn) -> Command:
        """The audio layer has just asked "Are you there?" and ends the call itself if nobody answers."""
        if turn.state["phase"] == "closing":
            return ClosingAgent.finish(turn, turn.scripts.goodbye())
        if turn.state["phase"] == "qa" and not turn.state.get("actionAsked"):
            turn.say(turn.scripts.actionQuestion())
            return turn.stay(actionAsked=True)
        return turn.stay()

    def journeyUpdate(self, turn: Turn) -> Command:
        confirmed = bool(turn.state.get("confirmMethod"))
        if turn.facts.resolution:
            line = turn.scripts.resolved() if confirmed else "The alert has been closed. Sorry to bother you. Goodbye."
            return turn.end(line, "cancelled_safe")
        if confirmed and turn.state["event"].get("moved"):
            turn.say(turn.scripts.locationUpdate())
        return turn.stay()

    def capped(self, turn: Turn) -> Command:
        return ClosingAgent.finish(turn, turn.scripts.goodbye())

    def callEnded(self, turn: Turn) -> Command:
        state, result = turn.state, self.result(turn.state)
        spoken = [key for key, _ in turn.scripts.briefingSegments()]
        turn.effect(
            "contact_called",
            f"Called {turn.facts.contactFullName}: {result.replace('_', ' ')}.",
            result=result,
            contact_action=state.get("action"),
            action_detail=state.get("actionDetail", ""),
            confirm_method=state.get("confirmMethod"),
            briefing_cursor=len(spoken) - len(state["remaining"]) if "remaining" in state else 0,
            unanswered=state.get("unanswered", []),
            repeats=state.get("repeats", 0),
            contact_said=state.get("lastSaid", ""),
        )
        return turn.stay(ended=result)

    def result(self, state: CallState) -> Result:
        reason, briefed = state["event"].get("reason") or "", state.get("briefed", False)
        if state.get("ended"):
            return state["ended"]
        if reason == "voicemail":
            return "voicemail"
        if state.get("action") in COMMITMENTS:
            return "committed"
        if reason.startswith("audio_failure"):
            return "failed"
        if reason.startswith(("no_response", "max_duration")):
            return "acknowledged_no_action" if briefed else "no_answer"
        return "hung_up_after_briefing" if briefed else "hung_up_before_briefing"


def buildGraph():
    """One compiled graph per call. ponytail: in-memory state, a Redis checkpointer when calls must survive a restart."""
    qa = QaAgent()
    graph = StateGraph(CallState, context_schema=CallContext)
    ends = ("greeting", "briefing", "qa", "closing", END)
    graph.add_node("router", Router(), destinations=("events", *ends))
    graph.add_node("events", Events(), destinations=(END,))
    graph.add_node("greeting", GreetingAgent(), destinations=ends)
    graph.add_node("briefing", BriefingAgent(qa), destinations=ends)
    graph.add_node("qa", qa, destinations=ends)
    graph.add_node("closing", ClosingAgent(), destinations=ends)
    graph.add_edge(START, "router")
    return graph.compile(checkpointer=InMemorySaver())
