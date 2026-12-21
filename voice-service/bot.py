"""Take a contact alert call in the browser: the audio and agent layers together.

    cd voice-service
    uv run --no-project --python 3.12 --with-requirements agent/requirements.txt python bot.py
    then open http://localhost:7860/client

You are Priya. NightShift is calling about Asha (dummy/scenarios.json, contactAlert).
With INTERNAL_API_URL and INTERNAL_API_TOKEN set, the result is also written to the web app's journey
log; the dummy journey must exist there. Logs go to logs/.
"""

import os
import uuid
from pathlib import Path

from dotenv import load_dotenv
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport

from agent.writeback import EventWriter
from audio.pipeline import session_log
from call import ContactCall
from dummy import SCENARIOS

load_dotenv()


async def bot(runner_args: RunnerArguments):  # Pipecat's runner looks for this name
    scenario = SCENARIOS["contactAlert"]
    callId = f"browser-{uuid.uuid4()}"
    with session_log(Path(__file__).with_name("logs")) as log:

        async def logEffect(effect):
            log.info(f"[AGENT] effect: {effect}")

        write = logEffect
        if os.getenv("INTERNAL_API_URL"):
            journeyId = scenario["callContext"]["journey_id"]
            write = EventWriter(os.environ["INTERNAL_API_URL"], os.environ["INTERNAL_API_TOKEN"], callId, journeyId)
        call = ContactCall(
            scenario["callContext"], callId=callId, escalation=scenario["extras"], onEffect=write, log=log
        )
        transport = await create_transport(runner_args, call.audio.transport_params())
        await call.run(transport, handleSigint=runner_args.handle_sigint)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
