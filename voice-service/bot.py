"""Take a call in the browser: the audio and agent layers together.

    cd voice-service
    uv run --no-project --python 3.12 --with-requirements agent/requirements.txt python bot.py
    then open http://localhost:7860/client

You are Priya. NightShift is calling about Asha (dummy/scenarios.json, contactAlert). The dummy times are
moved so the alert happened a minute before you connect, and what the bot knows is printed when you do.
Start it with SCENARIO=checkin in front of the command to be Asha, the traveller, and get the check-in instead.
With INTERNAL_API_URL and INTERNAL_API_TOKEN set, the result is also written to the web app's journey
log; the dummy journey must exist there. Logs go to logs/.
"""

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport

from agent.facts import buildIncidentFacts
from agent.scripts import Scripts
from audio.pipeline import session_log
from call import Call, CheckInCall, ContactCall
from dialer.api import NightShiftApi
from dummy import SCENARIOS, asIfNow

load_dotenv()


async def bot(runner_args: RunnerArguments):  # Pipecat's runner looks for this name
    scenario = asIfNow(SCENARIOS[os.getenv("SCENARIO", "contactAlert")], datetime.now(UTC))
    printCheatSheet(scenario)
    callId = f"browser-{uuid.uuid4()}"
    with session_log(Path(__file__).with_name("logs")) as log:
        call = dummyCall(scenario, callId, log)
        transport = await create_transport(runner_args, call.audio.transport_params())
        await call.run(transport, handleSigint=runner_args.handle_sigint)


def dummyCall(scenario: dict, callId: str, log: Any, transport: str = "webrtc") -> Call:
    """The scenario's call, writing its result to the web app if that is configured, else to the log."""

    url = os.getenv("INTERNAL_API_URL")
    api = NightShiftApi(url, os.environ["INTERNAL_API_TOKEN"]) if url else None

    async def write(effect):
        if api:
            await api.event(scenario["callContext"]["journey_id"], callId, **effect)
        else:
            log.info(f"[AGENT] effect: {effect}")

    shared = {"callId": callId, "transport": transport, "onEffect": write, "log": log}
    if scenario["purpose"] == "checkin":
        return CheckInCall(scenario["callContext"], **shared)
    return ContactCall(scenario["callContext"], escalation=scenario["extras"], **shared)


def printCheatSheet(scenario: dict) -> None:
    if scenario["purpose"] == "checkin":
        name = scenario["callContext"]["traveller"]["name"]
        print(f"""
==== You are {name}, travelling. The bot will ask "Are you okay?". ====
Try: "I'm fine", "no", "help me", "who is this?", "hold on", "yeah, I guess", "this is her friend", or silence.
""")
        return
    facts = buildIncidentFacts(scenario["callContext"], **scenario["extras"])
    print(
        f"""
==== You are {facts.contactFullName}, {facts.travellerName}'s {facts.relationship}. ====
The bot will ask "Am I speaking with {facts.contactName}?". Say "Yes, this is {facts.contactName}" or "Yes, speaking".
Everything the bot knows (it says "I don't know" to anything else):
{Scripts(facts, datetime.now(UTC)).factsText()}
Try: interrupt the briefing, "where is she?", "did you call the police?", "repeat that", "hold on",
"I'll call her now", then "no, that's all". Or say "this is her husband" to see it refuse to brief you.
"""
    )


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
