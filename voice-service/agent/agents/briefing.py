"""Delivers the facts in a fixed order from a template. The model is only asked when the contact cuts in with a question."""

from __future__ import annotations

import re

from langgraph.runtime import Runtime
from langgraph.types import Command

from agent.agents.base import Turn
from agent.agents.qa import QaAgent
from agent.prompts import questionsPrompt
from agent.state import CallContext, CallState
from audio.logic.text import normalize

REPEAT = re.compile(
    r"\b(?:repeat|say (?:that|it) again|come again|slow down|slower|didn't (?:catch|hear|get) (?:that|it))\b"
)
WAIT = re.compile(
    r"(?:(?:wait|stop|hold on|hang on|one (?:second|sec|minute|moment)|just|please|a (?:second|minute|moment)) ?)+"
)
CONTINUE = re.compile(
    r"(?:(?:ok|okay|yes|yeah|right|sure|sorry|go on|go ahead|continue|carry on|please|i'm (?:here|listening)) ?)+"
)
PANIC = re.compile(r"\boh (?:my )?(?:god|no)\b")
WHERE = re.compile(r"\b(?:where(?:'s| is| are| could)|location)\b")
NO_REPEAT = re.compile(r"\b(?:no need|don't (?:need|have) to|needn't|not necessary)\b")
# Without these the contact still knows everything that matters.
OPTIONAL = {"whereAgain", "handover"}


class BriefingAgent:
    def __init__(self, qa: QaAgent) -> None:
        self.qa = qa

    async def __call__(self, state: CallState, runtime: Runtime[CallContext]) -> Command:
        turn = Turn(state, runtime)
        everything = [key for key, _ in turn.scripts.briefingSegments()]
        if state.get("entering"):
            return self.play(turn, everything)

        said = normalize(turn.text)
        unheard = state.get("remaining", everything)
        cutOff = bool(set(unheard) - OPTIONAL)
        if REPEAT.search(said) and not NO_REPEAT.search(said):
            return self.play(turn, unheard if cutOff else everything, repeats=state.get("repeats", 0) + 1)
        if not cutOff:
            return turn.handOff("qa", entering=False)
        if WAIT.fullmatch(said):
            return turn.hold({})
        if CONTINUE.fullmatch(said):
            return self.play(turn, unheard, prefix="As I was saying,")
        if PANIC.search(said):
            return self.play(turn, ["where", *OPTIONAL], prefix=turn.scripts.calm())

        reply = await turn.ask(
            questionsPrompt(turn.scripts, actionAsked=False, midBriefing=True), self.qa.toolsFor(turn)
        )
        moved, update = self.qa.act(turn, reply)
        if moved:
            return moved
        if WHERE.search(said) and reply.text:
            unheard = [key for key in unheard if key != "where"]
        return self.play(turn, unheard, **update)

    def play(self, turn: Turn, keys: list[str], *, prefix: str = "", **update) -> Command:
        """Speak these segments, in template order. What was really heard is worked out next turn."""
        turn.say(prefix)
        repeats = update.get("repeats", turn.state.get("repeats", 0))
        if repeats > 3:
            turn.say(turn.scripts.offerText())
        segments = [[key, text] for key, text in turn.scripts.briefingSegments() if key in keys]
        for _, text in segments:
            turn.say(text)
        return turn.stay(sent=segments, remaining=[key for key, _ in segments], **update)
