"""Try the audio layer in the browser, no phone needed.

Setup:  pip install -r requirements.txt
        cp .env.example .env      (add ASSEMBLYAI_API_KEY and OPENAI_API_KEY)
Run:    python example_browser.py      then open http://localhost:7860/client

Pretend to be a different kind of call:
        CALL_PURPOSE=sos SPEECH_PROFILE=hesitant SAFE_WORD=pineapple python example_browser.py

Use a dummy journey (dummy/scenarios.json: checkin, hesitant, sos):
        SCENARIO=sos python example_browser.py

Things to try: talk over the bot and say "uh-huh" (ignored) vs "wait" (cuts it off);
say "help" mid-sentence (emergency flag at once); stay quiet (prompts, then give-up);
say "you've reached my voicemail, leave a message" first thing (voicemail hangs up).
Logs go to logs/call_<date>_<time>.log.

The LLM here is a tiny stand-in, to try the audio layer alone. For audio and agent together: ../bot.py
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.openai.responses.llm import OpenAIResponsesLLMService
from pipecat.workers.runner import WorkerRunner

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audio.pipeline import AudioHooks, AudioProcessing, session_log  # noqa: E402
from audio.settings.audio import AudioSettings  # noqa: E402
from dummy import SCENARIOS, audioContext  # noqa: E402

load_dotenv()

INSTRUCTION = """You are NightShift, a calm safety companion on a live voice call.
Everything you say is read aloud: one or two short sentences, no lists or symbols.
If the user sounds unsafe, stay calm, ask if they can talk, and tell them you are alerting their contact.
Never claim police or a human has been dispatched."""


def call_context_from_env() -> dict:
    """Stands in for GET /journeys/{id}/call-context from the context layer."""
    if os.getenv("SCENARIO"):
        return audioContext(SCENARIOS[os.environ["SCENARIO"]])
    return {
        "call_purpose": os.getenv("CALL_PURPOSE", "browser_test"),
        "speech_profile": os.getenv("SPEECH_PROFILE", "normal"),
        "safe_word": os.getenv("SAFE_WORD"),
        "user_first_name": os.getenv("USER_FIRST_NAME"),
        "call_id": "browser-test",
        "audio": {"transport": "webrtc"},  # browser, whatever the purpose says
    }


def stand_in_llm():
    return OpenAIResponsesLLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAIResponsesLLMService.Settings(
            model="gpt-6-luna",
            system_instruction=INSTRUCTION,
            reasoning=OpenAIResponsesLLMService.ReasoningConfig(effort="none"),
        ),
    )


async def run_bot(transport, runner_args: RunnerArguments, settings: AudioSettings):
    with session_log(Path(__file__).with_name("logs")) as log:

        async def on_emergency(match):
            log.warning(f"[AGENT] emergency hook: {match.phrase!r} (final={match.is_final}) -> would escalate now")

        async def on_silence(action):
            log.info(f"[AGENT] silence hook: {action}")

        async def on_voicemail(result):
            log.info(f"[AGENT] caller hook: {result}")

        async def on_turn_metrics(latency):
            log.info(f"[AGENT] latency hook: {latency.as_metrics()}")

        audio = AudioProcessing(
            settings,
            log=log,
            hooks=AudioHooks(
                on_emergency=on_emergency,
                on_silence=on_silence,
                on_voicemail=on_voicemail,
                on_turn_metrics=on_turn_metrics,
            ),
        )

        llm = stand_in_llm()
        context = LLMContext()
        user_agg, assistant_agg = LLMContextAggregatorPair(context, user_params=audio.user_aggregator_params())

        pipeline = Pipeline(
            [
                transport.input(),
                *audio.input_processors(),
                user_agg,
                llm,
                *audio.output_processors(),
                transport.output(),
                assistant_agg,
            ]
        )
        worker = PipelineWorker(
            pipeline, params=audio.pipeline_params(), observers=[audio.observer(transport.output())]
        )
        audio.attach(
            worker=worker,
            transport=transport,
            user_aggregator=user_agg,
            assistant_aggregator=assistant_agg,
            context=context,
        )
        runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
        await runner.add_workers(worker)
        await runner.run()


async def bot(runner_args: RunnerArguments):
    settings = AudioSettings.for_call(call_context_from_env())
    audio_for_params = AudioProcessing(settings)
    transport = await create_transport(runner_args, audio_for_params.transport_params())
    await run_bot(transport, runner_args, settings)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
