"""One call, to the contact or to the traveller: the audio and agent layers, built together from one call-context.

    call = ContactCall(callContext, callId=callSid, escalation={"reason": ..., "smsSentAt": ...}, transport="twilio")
    call = CheckInCall(callContext, callId=callSid, transport="twilio")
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
from dataclasses import replace
from typing import Any

from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

from agent.checkin.graph import buildCheckInGraph
from agent.facts import IncidentFacts, buildIncidentFacts
from agent.graph import buildGraph
from agent.service import LangGraphLLMService, defaultModel
from audio.pipeline import AudioHooks, AudioProcessing
from audio.settings import AudioSettings
from callcontext import audioContext


class Call:
    """What every call shares. A subclass says which purpose, which facts and which graph."""

    purpose: str
    makeGraph: Any  # () -> compiled graph
    makeModel: Any = staticmethod(lambda: None)  # () -> the graph's language model, if it uses one

    def __init__(
        self,
        callContext: Mapping[str, Any],
        *,
        callId: str,
        transport: str = "webrtc",
        onEffect: Any = None,
        hooks: AudioHooks | None = None,
        log: Any = None,
    ) -> None:
        self.facts = self.factsFrom(callContext)
        settings = audioContext(callContext, purpose=self.purpose, callId=callId, transport=transport)
        self.audio = AudioProcessing(AudioSettings.for_call(settings), hooks=hooks, log=log)
        self.brain = LangGraphLLMService(
            facts=self.facts, audio=self.audio, model=self.makeModel(), onEffect=onEffect, graph=self.makeGraph()
        )

    def factsFrom(self, callContext: Mapping[str, Any]) -> IncidentFacts:
        raise NotImplementedError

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
        await self.brain.updateJourney(self.factsFrom(callContext))


class ContactCall(Call):
    """Tells the trusted contact what happened."""

    purpose = "contact_alert"
    makeGraph = staticmethod(buildGraph)
    makeModel = staticmethod(defaultModel)

    def __init__(self, callContext: Mapping[str, Any], *, escalation: Mapping[str, Any] | None = None, **shared: Any):
        self.escalation = dict(escalation or {})  # keyword arguments of buildIncidentFacts
        super().__init__(callContext, **shared)

    def factsFrom(self, callContext: Mapping[str, Any]) -> IncidentFacts:
        return buildIncidentFacts(callContext, **self.escalation)


class CheckInCall(Call):
    """Asks the traveller if they are okay. Fixed lines only, no model."""

    purpose = "checkin"
    makeGraph = staticmethod(buildCheckInGraph)

    def factsFrom(self, callContext: Mapping[str, Any]) -> IncidentFacts:
        facts = buildIncidentFacts(callContext)
        # An earlier "I'm safe" settles an old alert, not this check-in.
        return replace(facts, resolution=None) if facts.resolution == "confirmed_safe" else facts
