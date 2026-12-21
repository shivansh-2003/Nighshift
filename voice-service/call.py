"""One contact alert call: the audio layer and the agent layer, built together from one call-context.

    call = ContactCall(callContext, callId=callSid, escalation={"reason": ..., "smsSentAt": ...}, transport="twilio")
    transport = await create_transport(runnerArgs, call.audio.transport_params())
    await call.run(transport)

What keeps the two in step:

* one call id: audio logs and traces, the graph's thread, the write-back's idempotency keys
* audio -> agent: finished turns and played words (LLMContext), silence, call start, why the call ended
* agent -> audio: speech, hold (pause_silence), hang up (end_call)
* a voice provider that dies ends the call, and the agent reports it as "failed"
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

from agent.facts import buildIncidentFacts
from agent.service import LangGraphLLMService
from audio.pipeline import AudioHooks, AudioProcessing
from audio.settings import AudioSettings
from callcontext import audioContext


class ContactCall:
    def __init__(
        self,
        callContext: Mapping[str, Any],
        *,
        callId: str,
        escalation: Mapping[str, Any] | None = None,  # keyword arguments of buildIncidentFacts
        transport: str = "webrtc",
        onEffect: Any = None,
        hooks: AudioHooks | None = None,
        log: Any = None,
    ) -> None:
        self.escalation = dict(escalation or {})
        self.facts = buildIncidentFacts(callContext, **self.escalation)
        settings = audioContext(callContext, purpose="contact_alert", callId=callId, transport=transport)
        self.audio = AudioProcessing(AudioSettings.for_call(settings), hooks=hooks, log=log)
        self.brain = LangGraphLLMService(facts=self.facts, audio=self.audio, onEffect=onEffect)

    def build(self, transport: BaseTransport) -> PipelineWorker:
        audio, context = self.audio, LLMContext()
        user, assistant = LLMContextAggregatorPair(context, user_params=audio.user_aggregator_params())
        pipeline = Pipeline(
            [
                transport.input(),
                *audio.input_processors(),
                user,
                self.brain,
                *audio.output_processors(),
                transport.output(),
                assistant,  # after the output: only words really played are remembered
            ]
        )
        worker = PipelineWorker(
            pipeline, params=audio.pipeline_params(), observers=[audio.observer(transport.output())]
        )
        audio.attach(
            worker=worker, transport=transport, user_aggregator=user, assistant_aggregator=assistant, context=context
        )
        self.brain.attach(worker)
        return worker

    async def run(self, transport: BaseTransport, *, handleSigint: bool = False) -> None:
        runner = WorkerRunner(handle_sigint=handleSigint)
        await runner.add_workers(self.build(transport))
        await runner.run()

    async def journeyChanged(self, callContext: Mapping[str, Any]) -> None:
        """A fresh call-context arrived mid-call, for example because the traveller is safe."""
        await self.brain.updateJourney(buildIncidentFacts(callContext, **self.escalation))
