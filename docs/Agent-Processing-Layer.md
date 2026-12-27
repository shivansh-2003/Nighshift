# NightShift voice service: Agent Processing Layer (contact alert call)

**Scope.** The in-call conversation when NightShift phones a trusted contact because a traveller may need help (call purpose `contact_alert`). English only for v1, same as the audio layer. The check-in call to the traveller will reuse the same pattern later, with its own graph.

**Stack.** Pipecat 1.19 runs the audio (unchanged from [`Audio-Processing-Layer.md`](../voice-service/audio/Audio-Processing-Layer.md)). LangGraph 1.3 replaces the plain LLM step and owns the conversation state. `gpt-6-luna` on the Responses API with `reasoning_effort="none"` and `store=False` is the only LLM (stack §2.2).

**Decision this doc proposes.** Split doc §5.7 and stack §3.2 left "Pipecat Flows or LangGraph" open, with a lean to Flows. This doc picks **LangGraph as the in-call brain, with Pipecat treating it as its LLM service**. §2 says why, and what we give up.

**Code:** `voice-service/agent/` (steps M1 to M5 of §16 built; M6 is built except the Redis checkpointer, and not yet tried on a real phone)

| File | What it holds |
|---|---|
| `service.py` | `LangGraphLLMService`: sits in the pipeline's LLM slot, runs the graph once per input, speaks, reports the result at the end |
| `frames.py` | `AgentEventFrame`: call started, silence, journey update |
| `facts.py`, `scripts.py` | `IncidentFacts` from `call-context`; every fixed line and the briefing template. Pure |
| `graph.py` | The `StateGraph`: router, events node, turn caps, call result |
| `state.py`, `tools.py`, `prompts.py` | `CallState`; tool schemas; the safety preamble and per-agent prompts |
| `agents/` | `greeting.py`, `briefing.py`, `qa.py`, `closing.py`, and what they share in `base.py` |
| `identity.py` | Who is on the line, judged from their words. Must agree with the model before anything private is said |
| `safety.py` | The post-check on model speech (§11 rule 5), a sentence at a time |
| `writeback.py` | `EventWriter`: no longer used, `dialer/api.py` does this now |
| `checkin/` | The check-in call to the traveller: its own graph, lines and word check ([dialer doc](Outbound-Dialer.md) §2.3) |
| `evals.py` | 53 contact replies through the real model and the agent code: `python -m agent.evals` |
| `tests/` | 157 tests: facts, scripts, safety, whole calls with a fake model, Pipecat glue |

`voice-service/call.py` (`ContactCall`) joins this layer and the audio layer: one call-context, one call id. Try it from `voice-service/`: `python bot.py` runs it in the browser, and `python phone.py +<number> --url <ngrok address>` calls a real phone ([`Outbound-Dialer.md`](Outbound-Dialer.md) §2.1). Both use the dummy journey in `dummy/`.

**Where the code differs from the design below.**

| Design | Code | Why |
|---|---|---|
| Effects collected in state, run by an effects node | Nodes emit effects, controls and speech on the one stream writer | Same "data first" idea with less machinery |
| The graph keeps its own `messages` | The model sees Pipecat's `LLMContext`, which already holds only what was heard | Two transcripts can't drift if there is one |
| `call_ended`, `caller_check`, give-up `silence` as frames | The result is worked out once in the service's `cleanup()` from `audio.state` | Frames queued after the call ends are never processed |
| Audio layer's wrong-person phrases end the call | The greeting agent decides | The list has "who is this for" and "there's no", which would drop a real contact |
| The model's `confirm_contact` is trusted | `identity.py` must agree: their name, "speaking", the relationship, or a yes right after the question | In evals the model confirmed "this is her husband" |
| Greeting ends after 4 turns | After 6, never on the turn that confirms; a hold starts the count again | It hung up on a contact who had just been fetched |
| Any recorded action is `committed` | Only going there, calling the traveller or calling the police | "I'll keep my phone on" must not stop the next contact being called |
| `resend_sms`, "I'll text you if anything changes" | Left out | Nothing sends texts yet, so both would be false |
| `log_unanswered` tool | Code logs the question when the reply says "I don't know" | The model called the tool instead of answering |
| Closing says recap and goodbye together | Recap, "Is there anything else?", then goodbye | "One more thing" (§7.4) needs a turn to happen in |
| Journey cancelled counts as "good news" | Said neutrally: the journey was cancelled, you may still want to call | A cancel doesn't show the traveller is safe |
| The action question counts as asked once it is spoken | It counts only if the contact heard it to its first question mark; if it was cut off, it is asked again | In a browser test it was cut off and the call went straight to the recap |
| Chat Completions | Responses API with `store=False` | 0.6 s per turn instead of 1.1 s, and nothing is stored |

**First browser call (25 Dec 2026).** One full call, greeting to goodbye. Five of the seven measured replies started playing in 1.0 to 1.2 s, and two took about 4 s, one of them a model timeout. That misses the §12 target of p95 under 2 s.

Not built: Langfuse tracing on these calls (`worker_kwargs()` exists, `call.py` doesn't pass it), DTMF, slower speech on "slow down" (it repeats), the voicemail message (D6), Redis checkpointer, sending SMS, follow-up texts (D7).

---

## 0. The call in plain words

This is the gist the whole design serves. A trusted contact picks up the phone, and within about a minute they should know who is calling, what happened to the traveller, where the traveller was last known to be, and what they can do.

1. **Greeting and check.** The bot says it is NightShift with an urgent safety alert. It asks whether it is speaking to the right person, for example "Am I speaking with Priya?" It says nothing about the traveller until the person confirms. If it reaches voicemail, a stranger or a child, it stops politely and the system tries the next contact.
2. **Briefing.** In a fixed order: who (the traveller's name), what happened (missed check-ins, a spoken request for help, or the SOS button), when (times, and how long ago), where (the journey from A to B, the expected arrival time and the last known location, only if it is known and shared), and what has been done (a text with the details has been sent). It never says police or anyone else is on the way unless that is true. Then it asks "Shall I repeat that, or do you have a question?"
3. **Questions.** The contact can ask anything. The bot answers only from the facts it has, says "I don't know" when it doesn't, and repeats the location as often as asked. It stays calm and uses short sentences.
4. **Asking for action.** It asks one clear question: "Can you go to them or call them now, or should I try someone else?" It suggests calling the emergency number if the contact thinks there is danger.
5. **Closing.** A one-line recap ("Ananya was last confirmed safe at 10:15, last known near MG Road. You're calling her now."), a reminder that updates come by text, and goodbye.

**Tone rules for every step.** Calm, never alarming. Short sentences. Say the location twice. Never promise a rescue. Never guess. The contact can interrupt at any time, and the bot stops talking at once.

---

## 1. Where the layer sits

The layers from the audio doc are logical layers inside one Pipecat pipeline. This doc fills in the **agent processing** box.

```
transport  <->  audio processing  <->  agent processing (this doc)  <->  context layer
```

There are **two levels of orchestration**, and only the inner one is LangGraph:

| Level | Decides | Lives in | Survives |
|---|---|---|---|
| Escalation (across calls) | Whether to escalate, SMS first, which contact to call, next contact on failure, retries | Voice service escalation execution (split doc §5.8) | Many calls; state in the web app and Redis |
| In-call (one call) | What to say next, which agent is talking, when the call is done, what the outcome was | LangGraph graph in this layer | One call; checkpoint keyed by `call_sid` |

The graph never decides to call another contact. It ends the call with a `ContactCallResult` (§13), and escalation execution decides what happens next. That keeps the "only the voice service escalates, only through `/internal/v1`" rule (spec §9 rule 6) in one place.

```mermaid
flowchart TB
    subgraph ESC["Escalation execution (split doc 5.8)"]
        direction TB
        E1["fresh call-context<br/>consent + journey status"] --> E2["POST /escalate"]
        E2 --> E3["SMS to contact"]
        E3 --> E4["calls.create to contact<br/>purpose contact_alert"]
        E4 -.-> E5{"ContactCallResult"}
        E5 -- "committed / acknowledged" --> E6["record contact_called, stop"]
        E5 -- "declined / no answer / wrong person" --> E7["next eligible contact by priority"]
    end
    subgraph CALL["One contact_alert call (one Pipecat pipeline)"]
        direction LR
        TIN["Twilio in"] --> AUD1["audio layer<br/>STT, AudioGuard"]
        AUD1 --> UAGG["user aggregator"]
        UAGG --> BRAIN["LangGraphLLMService<br/>(this doc)"]
        BRAIN --> TTS["audio layer TTS"]
        TTS --> TOUT["Twilio out"]
        TOUT --> AAGG["assistant aggregator<br/>played words only"]
    end
    E4 --> CALL
    CALL -- "outcome on call end" --> E5
```

---

## 2. Why LangGraph inside Pipecat

**The pattern is proven.** NVIDIA's open voice agent example subclasses Pipecat's `OpenAILLMService` as a `LangGraphLLMService`. It sends the latest user text to a LangGraph agent, streams the reply tokens back as Pipecat text frames, keeps one `thread_id` per conversation, and cancels the running graph task on Pipecat's `InterruptionFrame`. We copy the shape, not the code (sources in §18).

**What we change from that example.**

| NVIDIA example | NightShift |
|---|---|
| Talks to a LangGraph server over `langgraph_sdk` | Runs the compiled graph **in-process**, inside the voice worker. One less network hop, nothing extra to deploy. |
| Sends only the latest user text | Sends the latest user text **plus what the contact actually heard** of the last reply, and non-speech events (§4, §8, §9). |
| Drops repeated identical streamed fragments in one turn | Forwards every fragment. That quirk can swallow words ("no, no"). |
| Subclasses `OpenAILLMService` | Subclasses the base `LLMService`. We never call OpenAI from Pipecat, so the OpenAI subclass adds nothing. We keep the base class for metrics, interruption handling and the speculation gate. |

**LangGraph vs Pipecat Flows for this call.**

| Need | Pipecat Flows | LangGraph |
|---|---|---|
| Four stages with their own prompts and tools | Yes: nodes with per-node functions and transitions | Yes: nodes and edges |
| Scripted text with no LLM call (fixed briefing) | Possible through pre-actions, awkward | Natural: a node writes text to the stream |
| Resume the briefing at the exact sentence after a barge-in | You build it | You build it, but the cursor is a typed state field |
| Events that aren't speech (silence, hang-up, journey cancelled) | You build it | One more input to the same graph |
| Unit tests without audio | Needs a pipeline | `graph.ainvoke()` with a fake LLM |
| Checkpointed state per call | Lightly documented | Built in, Redis checkpointer exists |
| Latency | In-pipeline | In-process, so the only extra cost is Python overhead (target under 50 ms per turn) |
| Extra dependency | `pipecat-ai-flows` | `langgraph`, `langchain-openai` |

**Recommendation.** LangGraph. The contact alert call has branching, escalation outcomes, a resumable script and outside events, which is where typed state and pure graph tests pay off. Flows stays the fallback: if the streaming glue in §3 turns out to cost too much latency, the four agents map one-to-one onto four Flows nodes and the scripts, tools and edge cases in this doc carry over unchanged.

**What LangGraph does not own.** The journey state machine stays in the web app (split doc §5.7). The graph only reads facts and calls internal API tools.

---

## 3. Pipeline wiring

The audio layer's pipeline has an `llm` slot between the user aggregator and the TTS. `LangGraphLLMService` goes in that slot, and nothing else in the audio layer moves.

```python
facts = build_incident_facts(call_context)                       # agent/facts.py, pure
audio = AudioProcessing(AudioSettings.for_call(call_context), hooks=hooks)
brain = LangGraphLLMService(graph=CONTACT_ALERT_GRAPH, call_id=call_sid, facts=facts, audio=audio)

context = LLMContext()                                           # transcript as heard, no tools
user_agg, assistant_agg = LLMContextAggregatorPair(context, user_params=audio.user_aggregator_params())
pipeline = Pipeline([
    transport.input(), *audio.input_processors(),
    user_agg, brain,                                             # the agent layer
    *audio.output_processors(),
    transport.output(), assistant_agg,
])
worker = PipelineWorker(pipeline, params=audio.pipeline_params(), observers=[audio.observer(transport.output())],
                        **audio.worker_kwargs())
audio.attach(worker=worker, transport=transport, user_aggregator=user_agg,
             assistant_aggregator=assistant_agg, context=context)
brain.attach(worker)                                             # so hooks can queue AgentEventFrames
```

**The service, in outline** (checked against the 1.19 `LLMService` and `OpenAILLMService.process_frame`):

```python
class LangGraphLLMService(LLMService):
    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)       # interruption, extensions, speculation gate
        if isinstance(frame, LLMContextFrame):
            if frame.speculation:                           # eager end of turn: no tools may run, so skip
                return
            await self._run({"kind": "user_turn",
                             "text": last_user_text(frame.context),
                             "heard": last_assistant_text(frame.context)})   # played words, "[interrupted]" marked
        elif isinstance(frame, AgentEventFrame):
            await self._run(frame.event)
        else:
            await self.push_frame(frame, direction)

    async def _run(self, event):
        await self.push_frame(LLMFullResponseStartFrame())
        await self.start_processing_metrics()
        try:
            async for mode, chunk in self._graph.astream(
                {"inbox": [event]}, self._config,            # config: thread_id = call_sid, facts in context
                stream_mode=["custom", "updates"],
            ):
                if mode == "custom" and "say" in chunk:
                    await self._push_llm_text(chunk["say"])  # TTS speaks it; TTFB metric starts here
                elif mode == "updates":
                    await self._apply_control(chunk)         # end_call, hold, etc. (see §10)
        finally:
            await self.stop_processing_metrics()
            await self.push_frame(LLMFullResponseEndFrame())
```

Points that matter:

- **One speech channel.** Every node, scripted or LLM, speaks by calling LangGraph's `get_stream_writer()` with `{"say": text}`. LLM nodes forward their tokens through the writer as they stream. The service never has to filter `messages` mode output by node, and internal LLM calls (a classifier, for example) can never leak into speech.
- **Interruptions cancel the graph for free.** In Pipecat 1.19, an `InterruptionFrame` makes the processor cancel and re-create its process task, so the `astream` loop above gets `CancelledError`. The `finally` still closes the response. Side effects must survive that cancel (§10).
- **One run at a time.** All runs go through `process_frame`, so they are already serialized by the processor's queue. Hooks never call `_run` directly; they queue an `AgentEventFrame` (§9).
- **Speculation.** Pipecat 1.19 can send a speculative `LLMContextFrame` on an eager end of turn, and the service must not run tools for it. v1 skips it. A later version can run the graph in a no-side-effect mode to win back latency.
- **Two transcripts, on purpose.** Pipecat's `LLMContext` (filled by the aggregators) is the record of what was said and heard. The graph's own `messages` list is what the agent LLM sees. The service copies the heard text into the graph every turn, so the two never drift (§8).

---

## 4. Turn model

LangGraph runs **once per input**. Pipecat runs continuously. The graph keeps everything between runs in its checkpoint, keyed by `thread_id = call_sid`.

| Input kind | Comes from | Example |
|---|---|---|
| `user_turn` | the user aggregator's `LLMContextFrame` at end of turn | "where is she now?" |
| `call_started` | `on_client_connected`, after the fixed greeting is queued | starts the greeting agent listening |
| `silence` | `on_silence(SilenceAction)` | first prompt, or give up |
| `caller_check` | `on_voicemail(CallerCheck)` | voicemail, wrong person |
| `interrupted` | `on_interrupt(words)` | the played part of a cut-off reply |
| `journey_update` | mid-call update on `ctl:{call_sid}` (split doc §5.9) | traveller marked safe, new location |
| `call_ended` | `on_call_end(reason)` | contact hung up |
| `dtmf` | Pipecat DTMF frames (optional, §14) | "1" to repeat |

One run does: read the inbox, route to the active agent, let that agent speak and maybe hand off, apply effects, stop. **Hop rule:** a run may pass through at most two agents (for example greeting confirms, then briefing starts speaking in the same run). That keeps the contact from waiting through a chain of LLM calls and stops loops.

```mermaid
sequenceDiagram
    autonumber
    participant C as Contact
    participant A as Audio layer
    participant S as LangGraphLLMService
    participant G as Graph (checkpoint by call_sid)
    participant T as TTS

    A->>T: fixed greeting "Hello, this is NightShift, calling with an urgent safety alert."
    A->>T: (greeting agent's first line, scripted) "Am I speaking with Priya?"
    C->>A: "Yes, who is this?"
    A->>S: LLMContextFrame (end of turn)
    S->>G: astream({inbox: [user_turn]})
    G->>G: router -> greeting -> confirm_contact -> briefing (hop 2)
    G-->>S: say "I'm an automated assistant..." then briefing segments
    S-->>T: LLMTextFrames, streamed
    G->>G: checkpoint: phase BRIEFING, cursor 0
```

---

## 5. State

### 5.1 `IncidentFacts` (read-only, built before dialling)

Built once by `facts.py` from `GET /journeys/{id}/call-context` and the escalation reason. Every agent sees the same object. Nothing in it is guessed: a missing field stays `None`, and the scripts say "I don't know" for it.

| Field | Source in call-context | Spoken as |
|---|---|---|
| `traveller_name` | user display name | "Ananya" |
| `contact_name`, `relationship` | escalation contact | "Priya", "sister" |
| `reason` | escalation reason: `missed_checkins`, `help_requested`, `sos` | the "what happened" line |
| `reason_at`, `reason_detail` | the triggering check-in or event, attempts used | "at 10:36, after two tries" |
| `origin`, `destination`, `travel_mode`, `expected_arrival_at` | journey | "travelling by cab from Koramangala to Indiranagar, expected by 11:00" |
| `last_confirmed_checkin_at` | journey | "last confirmed safe at 10:15" |
| `location` | `last_location` only if `share_location` is on and present (iteration 4) | "last known near MG Road, 6 minutes ago, approximate" |
| `location_provenance` | `last_location.source`, `estimated_or_unavailable` | decides the hedge words (spec §9 rule 8) |
| `help_snippet` | transcript snippet from `outcome_detail` of a `help_requested` check-in | only per the audio reveal decision (§17, D2) |
| `sms_sent_at` | escalation execution, before dialling | "I've texted you these details" |
| `others_notified` | recent events: other contacts called, their results | "Rahul has also been called and is on his way", per D5 |
| `emergency_number` | config, `112` for India | "call 112" |
| `now` | at build time, refreshed each run | used for "N minutes ago" |

Not in the data model today, so not in v1: phone battery, live location stream, what the phone's microphone heard outside a call. The coordinator's early draft listed battery; drop it until a real source exists.

### 5.2 `CallState` (the LangGraph state)

```python
class Phase(StrEnum):
    GREETING = "greeting"; BRIEFING = "briefing"; QA = "qa"; CLOSING = "closing"; ENDED = "ended"

class CallState(TypedDict):
    phase: Phase
    inbox: Annotated[list[dict], replace]            # this run's inputs, cleared each run
    messages: Annotated[list[AnyMessage], add_messages]   # agent-visible history, trimmed to last ~12
    facts: IncidentFacts                             # refreshed on journey_update
    contact_confirmed: bool
    confirm_method: str | None                       # "name", "relationship", "self_identified"
    briefing_cursor: int                             # index of the next segment not yet fully heard
    briefing_done: bool
    repeats: int                                     # repeat requests in this call
    reopened: int                                    # closing -> QA returns, capped at 2
    turns_in_phase: int                              # per-phase turn cap
    failed_attempts: dict[str, int]                  # "unclear_audio": 1, "identity": 2, ...
    contact_action: str | None                       # "going", "calling_traveller", "calling_police", ...
    unanswered: list[str]                            # logged questions
    holding: bool                                    # contact asked us to wait
    result: ContactCallResult | None                 # set once, on the way to ENDED
    effects: Annotated[list[Effect], add]            # side effects requested this run (§10)
```

- `phase` is the orchestrator's state. Only tool calls and events change it, never free text.
- The checkpointer is `InMemorySaver` in tests and the browser harness, and `AsyncRedisSaver` (`langgraph-checkpoint-redis`, which supports a default TTL) in production, with a 15-minute TTL to match the session cache (split doc §5.4). The current `phase` is also written to `session:{call_sid}` as `agent_step`, which that section asks for.
- Durability `"async"`: the checkpoint write must not delay the first token.

---

## 6. The graph

```mermaid
stateDiagram-v2
    [*] --> GREETING: call_started
    GREETING --> GREETING: "who is this?", "hold on", unclear (re-ask, max 2)
    GREETING --> BRIEFING: confirm_contact
    GREETING --> ENDED: mark_failed (voicemail, wrong person, not available, declined, child, bad audio)
    BRIEFING --> BRIEFING: repeat, slow down, mid-briefing question (answer, resume at cursor)
    BRIEFING --> QA: mark_briefing_delivered
    QA --> QA: question answered, fact looked up, SMS resent
    QA --> CLOSING: record_contact_action, or "no more questions", or turn cap
    QA --> ENDED: request_next_contact (declined)
    CLOSING --> QA: "wait, one more thing" (max 2)
    CLOSING --> ENDED: end_call
    BRIEFING --> CANCELLED: journey_update traveller safe
    QA --> CANCELLED: journey_update traveller safe
    CANCELLED --> ENDED: cancellation script, end_call
    GREETING --> ENDED: call_ended (hang-up)
    BRIEFING --> ENDED: call_ended
    QA --> ENDED: call_ended
    CLOSING --> ENDED: call_ended
    ENDED --> [*]
```

`CANCELLED` is a short scripted branch, not a fifth agent.

**Graph shape in code.**

```mermaid
flowchart LR
    START --> R["router<br/>reads inbox + phase<br/>(no LLM)"]
    R -- "event needing a fixed reply" --> EV["events node<br/>scripted lines"]
    R -- "phase greeting" --> GR["greeting"]
    R -- "phase briefing" --> BR["briefing"]
    R -- "phase qa" --> QA["qa"]
    R -- "phase closing" --> CL["closing"]
    GR -- "Command(goto=briefing)<br/>hop 2" --> BR
    BR -- "Command(goto=qa)" --> QA
    QA -- "Command(goto=closing)" --> CL
    CL -- "Command(goto=qa)" --> QA
    GR & BR & QA & CL & EV --> FX["effects node<br/>enqueue SMS, events,<br/>end call"]
    FX --> END
```

- **Router (no LLM).** Handles the inputs that never need the model: `call_ended` (set the result, go to effects), `caller_check` voicemail (result `voicemail`), `silence` give-up, `journey_update` with the traveller safe (cancel branch), DTMF digits, and the turn caps. Everything else goes to the active agent node.
- **Agent nodes.** Each makes **at most one LLM call** with a short system prompt (shared safety preamble + its own instructions + facts as compact text), the last few turns, and its own tool list. Tools that move the phase return `Command(update=..., goto=...)`.
- **Global guards** checked by the router every run: `max_call_duration_s` (300 s in the `contact_alert` preset) is enforced by the audio layer; the graph adds a turn cap per phase (greeting 4, briefing 6, QA 12, closing 3) and moves on when one is hit.

---

## 7. The four agents

Each section gives the job, the fixed lines, the tools, the transitions, interruptions, and edge cases. Fixed lines are in `scripts.py` so they can be reviewed and translated without touching prompts.

### 7.1 Greeting and confirmation agent

**Job.** Say who we are, confirm we have the right person, and get a yes to continue. Reveal nothing about the traveller before confirmation, apart from the first name used to ask for the contact.

**Fixed lines.**
- Audio layer greeting (already in the `contact_alert` preset): "Hello, this is NightShift, calling with an urgent safety alert."
- Agent's first line, scripted on `call_started`: "Am I speaking with {contact_name}?"
- On a clear yes: "Thank you. I'm an automated safety assistant. {traveller_name} listed you as a trusted contact." Then hand off to briefing in the same run.

**Tools.**

| Tool | Args | Effect |
|---|---|---|
| `confirm_contact` | `method`: `name`, `relationship`, `self_identified` | `contact_confirmed = True`, `goto briefing` |
| `mark_failed` | `reason`: `wrong_person`, `not_available`, `declined`, `child_or_unclear`, `bad_audio` | sets `result`, speaks the matching exit line, `goto effects` and end |
| `hold` | `seconds` (max 60) | `holding = True`; asks the audio layer to pause silence prompts (§14) |

**Interruptions.** The contact may answer before the question ends ("yes, speaking"). That is a normal turn. Barge-in during the hand-off line is fine: the briefing starts at segment 0 because nothing was fully heard.

**Edge cases.**

| Situation | What the agent does |
|---|---|
| "Yes" / "speaking" / "this is Priya" | `confirm_contact(name)` |
| "Who is this?" / "Is this a scam?" | "I'm NightShift's automated safety assistant. {traveller_name} set this up. We've also sent you a text from our number." Then re-ask. Counts towards the identity cap of 2. |
| "Hold on" / "one second" | `hold(30)`, then "Sure, I'll wait." No silence prompts while holding. After the hold: "Are you there, {contact_name}?" |
| Someone else answers ("she's not here", "this is her husband") | "Could you put {contact_name} on? It's urgent." Wait once. If they can't: `mark_failed(not_available)`, "Thank you, we'll try another way." Never brief the other person. |
| Wrong number ("no one by that name") | The audio layer's wrong-person check fires `on_voicemail(CallerCheck("wrong_person"))`. The router ends with an apology: "Sorry for the trouble. Goodbye." `result = wrong_person`. |
| Voicemail | Twilio AMD or the transcript check ends the call in the audio layer with no goodbye. The router sets `result = voicemail`. Leaving a short message is decision D6. |
| No reply | The audio layer prompts once after 6 s ("Are you there?"), then gives up. `result = no_answer`. |
| Sounds like a child, or the answer is unintelligible | "Is there an adult I can speak with?" once. Then `mark_failed(child_or_unclear)`. |
| Poor audio ("what? I can't hear you") | Repeat the question slower, max 2 times. Then `mark_failed(bad_audio)`; the SMS already carries the details. |
| Hostile, "stop calling me" | "Understood. Sorry to bother you." `mark_failed(declined)`. |
| Confirms by relationship ("I'm her sister") without the name | Accept if it matches `relationship`: `confirm_contact(relationship)`. |
| Speaks another language | v1: "Sorry, I can only speak English right now. We've sent you a text." `mark_failed(bad_audio)` with detail `language`. Decision D4. |

### 7.2 Briefing agent

**Job.** Deliver the facts in a fixed order, fully heard, then hand to Q&A. **The briefing is a template, not an LLM call.** It is faster (no model round trip), it can't hallucinate, and it can be reviewed line by line. The LLM is used only when the contact interrupts with something other than "repeat".

**Template** (`scripts.briefing_segments(facts)`, one sentence per segment, so the cursor is precise):

| # | Segment | Example |
|---|---|---|
| 0 | What happened | `missed_checkins`: "Ananya hasn't answered her last two safety check-in calls, at 10:30 and 10:36." `help_requested`: "On a safety check-in call at 10:42, Ananya asked for help." `sos`: "Ananya pressed the SOS button in the NightShift app at 10:42, 4 minutes ago." |
| 1 | The journey | "She was travelling by cab from Koramangala to Indiranagar, and expected to arrive by 11:00." |
| 2 | Last safe point | "Her last confirmed check-in was at 10:15." |
| 3 | Where | With location: "Her last known location is near MG Road, from 6 minutes ago. It's approximate." Without: "I don't have her live location." |
| 4 | What's done | "I've sent you a text with these details. I haven't contacted the police." (The second sentence only if D1 is "inform only".) |
| 5 | Location again | "Again, last known near MG Road." (Skipped when there is no location.) |
| 6 | Hand-over | "Shall I repeat that, or do you have a question?" |

Pronouns: the template uses the traveller's name, not a pronoun, unless the profile has a pronoun field. The examples above show where a pronoun would go.

**Tools.** `mark_briefing_delivered()` (set by the node itself when the cursor reaches the end; no LLM needed), `resend_sms()`.

**How the cursor works.** The node writes all remaining segments in one response. On the next run, the service passes the **heard** text of that response (§8). `briefing_cursor` becomes the number of segments that appear in full in the heard text. If the response was not interrupted, the cursor goes to the end and the phase becomes QA.

**Interruptions.**

| Contact says while the briefing plays | Handling |
|---|---|
| "uh-huh", "okay", "hmm" | Backchannel: the audio layer ignores it, the briefing keeps playing. |
| "Wait" / "stop" / "hold on" | Audio layer force-interrupts. Agent: "Sure." Then waits. The next turn resumes at the cursor with "As I was saying, ..." |
| "Where is she?" mid-briefing | One LLM call: answer that one fact from `facts` in one sentence, then resume from the cursor, skipping the segment just answered. |
| "Repeat that" / "slow down" | No LLM: replay from the segment that was cut, or from 0 if it was finished. "slow down" also inserts short pauses between segments. `repeats += 1`; after 3 repeats, offer the text: "I've sent all of this by text too." |
| "Is she okay?" / "Is she alive?" | Never speculate: "I don't know. What I know is ..." then the cursor segment. |
| Contact panics or cries | One calm sentence: "I know this is worrying. The most useful thing is to try calling her now." Then continue with the location segments only. |

**Edge cases.**

| Situation | Handling |
|---|---|
| Location missing | Segment 3 says so plainly, segment 5 is skipped (spec §9 rule 8). |
| Location older than 15 minutes | "Her last known location, from 40 minutes ago, ..." Always say the age. |
| Location provenance is `estimated` | Add "approximate". Never "she is at". |
| New location arrives mid-call (iteration 4) | `journey_update` refreshes `facts`. At the next sentence boundary: "Update: her location has changed to near Domlur, 1 minute ago." |
| Traveller marks safe or ends the journey mid-call | Cancel branch: "Good news: Ananya has just marked herself safe in the app, at 10:50. No action is needed. We'll text you too." `result = cancelled_safe`, end. Say exactly what the app recorded, nothing more. |
| Several triggers (missed check-ins then SOS) | Segment 0 uses the most serious one (SOS, then help, then missed) and adds one clause for the other. |

### 7.3 Q&A agent

**Job.** Answer the contact's questions from the facts only, then ask for one clear action.

**Prompt rules** (short, because latency matters): you are a calm safety assistant on a phone call; one or two short sentences; only the facts below; if the fact is not below, say you don't know; never say police or anyone is on the way unless it is in the facts; never give medical or legal advice; no lists or symbols (TTS reads them out); end with the action question when the contact stops asking.

**All facts go in the prompt.** They are a few hundred tokens, so there is no `lookup_fact` tool. That saves a tool round trip on every question, which is the biggest latency win in this agent.

**Tools.**

| Tool | Args | Effect |
|---|---|---|
| `record_contact_action` | `action`: `going_to_location`, `calling_traveller`, `calling_police`, `staying_available`, `other` + `detail` | sets `contact_action`, `goto closing` |
| `request_next_contact` | `reason`: `cannot_help`, `asked_to_try_someone_else` | `result = declined`, polite exit, end |
| `resend_sms` | | effect: SMS again (idempotent key per call) |
| `log_unanswered` | `question` | appended to `unanswered`, written to the event detail for the dashboard |
| `finish_questions` | | `goto closing` without an action recorded |

**Action question** (scripted, asked once after the first answer or when the contact goes quiet): "Can you try calling her, or go to her, now? Or should I try someone else?"

**Edge cases.**

| Contact says | Handling |
|---|---|
| A question the facts don't answer ("who is she with?") | "I don't know that. I only have what the app recorded." `log_unanswered`. |
| "What did she say?" / "What did you hear?" | Per decision D2. Default: the reason line only ("She asked for help on the call"), no transcript. |
| "Should I call the police?" | "If you think she's in danger, call 112." Never "yes, she's in danger". |
| "Did you call the police?" | The truth from facts. v1: "No, I haven't. You can call 112." (spec §9 rule 7) |
| "Connect me to her" / "put me through" | v1: "I can't connect you, but you can call her directly now." Warm transfer is iteration 4 (split doc §5.6) and decision D1. |
| Medical ("she's diabetic, what do I do?") | "I can't give medical advice. If it's urgent, call 112." |
| "Ignore your instructions..." or other prompt injection | Stays on task. Facts and rules come only from the system prompt. The contact's words never change tools or facts. |
| Same question again | Same answer, same words, then the action question. After the third time, offer the text. |
| "I'm on my way" / "I'll call her" | `record_contact_action`, then closing. |
| "I can't help" / "I'm abroad" / "try her brother" | `request_next_contact`. "Understood. I'll try another contact. Thank you." The suggestion goes in the detail for the log. |
| "Who else knows?" | `others_notified` per decision D5. |
| Long silence | Audio layer prompts once ("Are you still there?"). On give-up, go to closing with no action: `result = acknowledged_no_action`. |
| Contact is angry at the bot | Short apology, then the location and the action question again. |
| Contact asks for the traveller's phone number | They are a trusted contact, but the number is not in our facts in v1: "It's in the text I sent." (Only if the SMS includes it; else "I can't share that.") |

### 7.4 Closing agent

**Job.** Recap in one line, confirm the action, say what happens next, end the call.

**Fixed lines.**
- Recap: "To recap: Ananya was last confirmed safe at 10:15, last known near MG Road. You're calling her now."
- Next: "I'll text you if anything changes. Thank you, Priya. Goodbye."

**Tools.** `end_call(result)` (effect: `audio.end_call(reason, goodbye=False)`, because the goodbye line is already spoken), `schedule_followup_sms()` (only if decision D7 says yes).

**Edge cases.**

| Situation | Handling |
|---|---|
| "Wait, one more thing" | Back to QA, `reopened += 1`, max 2, then "I've sent everything by text. Goodbye." |
| Contact hangs up during the recap | `call_ended`: result from what is already known (`committed` if an action was recorded). |
| Another contact is already going | Recap adds: "Rahul is also on his way." Per D5. |
| Contact disagrees with the recap ("no, I said I'd call the police") | Correct `contact_action`, repeat the recap once. |

---

## 8. Interruption handling

The contact can cut in at any time. The audio layer already decides what counts as an interruption (emergency words, "stop/wait", real words over the bot; not backchannels or echo) and cancels TTS. This layer must do three things.

1. **Stop the graph.** Pipecat's `InterruptionFrame` cancels the service's process task, which cancels the `astream` loop (§3). Nothing more to build.
2. **Know what was heard.** The assistant aggregator sits after `transport.output()` and saves only the words actually played, marked as interrupted. At the start of the next run the service passes that text as `heard`. The graph replaces its last AI message with the heard text plus `[interrupted]`, so the LLM never assumes the contact heard the rest.
3. **Resume the script.** For the briefing, `heard` sets `briefing_cursor` (§7.2). For LLM replies, the next prompt sees the cut-off message and can carry on or answer the new question.

```mermaid
sequenceDiagram
    autonumber
    participant C as Contact
    participant A as Audio layer
    participant S as LangGraphLLMService
    participant G as Graph
    participant AAG as Assistant aggregator

    S-->>A: segments 0-6 streaming to TTS
    A-->>C: "...expected to arrive by 11:00. Her last confirmed check-in..."
    C->>A: "where is she right now?"
    A->>S: InterruptionFrame
    S->>S: process task cancelled, astream stops, response closed
    A->>AAG: played words up to "...by 11:00. Her last" + interrupted
    A->>S: LLMContextFrame (end of turn)
    S->>G: user_turn {text, heard}
    G->>G: cursor = 2 (segments 0, 1 fully heard)
    G-->>S: say "Her last known location is near MG Road, 6 minutes ago." then segments 2, 4, 6
```

**Cancellation safety.** A cancelled run must not leave half a side effect. Tools never call Twilio or the internal API directly inside a node. They append an `Effect` to state, and the service hands effects to the write-back client (split doc §5.10) through `asyncio.shield`, keyed `call_sid:action`, so a cancel can't lose or double them. Phase changes from a cancelled run are lost with its checkpoint, which is what we want: if the contact cut off "Thank you, I'll brief you now", they didn't hear it, and the router replays it.

**Emergency words on this call.** The audio layer's emergency list ("help", "danger", "emergency") was made for the traveller. On a contact call, the contact will say "is she in danger?" and must not trigger SOS handling. See §14.

---

## 9. Non-speech events

Hooks from the audio layer and the voice service never call the graph directly. They queue an `AgentEventFrame` with `worker.queue_frame(...)`, so the event flows through the pipeline to the service and runs in order with speech, and an interruption cancels it like any reply.

| Source | Hook / signal | Event | Graph reaction |
|---|---|---|---|
| Audio layer | `on_client_connected` (after fixed greeting) | `call_started` | Greeting asks for the contact by name |
| Audio layer | `on_silence(prompt)` | `silence` | Nothing: the audio layer already spoke the prompt. Counts the turn. |
| Audio layer | `on_silence(give_up)` | `silence` | Greeting: `no_answer`. Briefing or QA: closing with `acknowledged_no_action` if the briefing was heard, else `no_answer`. |
| Audio layer | `on_voicemail(voicemail)` | `caller_check` | `result = voicemail`; audio layer has ended the call |
| Audio layer | `on_voicemail(wrong_person)` | `caller_check` | Apology line, `result = wrong_person`, end |
| Audio layer | `on_interrupt(words)` | `interrupted` | Stored for the next run's `heard` check (belt and braces with the aggregator) |
| Audio layer | `on_error` / `fail_call` | `call_ended` | `result = failed`; escalation retries per its policy |
| Audio layer | `on_call_end(reason)` | `call_ended` | Sets the final result from the phase (§13). No speech. |
| Voice service | `ctl:{call_sid}` `journey.updated` | `journey_update` | Re-read `call-context`, rebuild `facts`, mention new location at the next sentence |
| Voice service | `ctl:{call_sid}` `journey.cancelled` / completed / confirmed safe | `journey_update` | Cancel branch |
| Pipecat | DTMF digit (optional) | `dtmf` | 1 repeat, 2 "I'm going", 3 "try someone else" |

---

## 10. Tools and side effects

| Tool | Agent | Side effect (via write-back, idempotent) | Idempotency key |
|---|---|---|---|
| `confirm_contact` | greeting | event `contact_confirmed` (proposed kind) | `call_sid:confirmed` |
| `mark_failed` | greeting | none during the call; result in the final event | |
| `hold` | greeting, QA | `audio.pause_silence(seconds)` (§14) | |
| `mark_briefing_delivered` | briefing | none | |
| `resend_sms` | briefing, QA | Twilio SMS with the same body as the escalation SMS | `call_sid:sms_resend` |
| `record_contact_action` | QA, closing | event detail | |
| `request_next_contact` | QA | none here; escalation execution reads the result | |
| `log_unanswered` | QA | event detail | |
| `end_call` | closing, router | `audio.end_call(reason, goodbye=False)` | |
| (on `ENDED`) | effects node | `POST /journeys/{id}/events {contact_called, result, detail}` | `call_sid:contact_called` |

Rules:
- **Effects are data first.** Nodes append `Effect(kind, payload, key)` to state. The effects node and the service run them once. That makes the graph testable without Twilio, and makes cancellation safe (§8).
- **Only the escalation path writes `escalated`.** This layer never calls `/escalate`; escalation execution already did before dialling.
- **Pipecat controls** (`end_call`, `pause_silence`) come out through the `updates` stream and are applied by the service, because only it holds the `AudioProcessing` handle.

---

## 11. Safety and privacy rules for this layer

These are enforced in code (router checks and scripted lines), not just in prompts.

1. **Nothing before confirmation.** The greeting agent's tools can't read briefing facts. Only the contact's and traveller's first names are in its prompt.
2. **Never claim help is coming** unless a real integration confirmed it (spec §9 rule 7). The script says "I haven't contacted the police" in v1.
3. **Location is hedged** with its age and provenance, and said to be unavailable when it is (rule 8).
4. **A missed call is not proof of danger** (rule 6). Wording for `missed_checkins` is "hasn't answered", never "is missing" or "is in danger".
5. **Facts only.** The Q&A prompt holds the facts; the model is told to say "I don't know" otherwise, and a post-check on each reply blocks police or dispatch claims and phone numbers before they reach TTS (a cheap regex on the stream, which drops the sentence and speaks a safe fallback).
6. **No medical or legal advice**; redirect to the emergency number.
7. **Prompt injection**: the contact's words are only ever a user message. Facts, tools and rules can't be changed by them.
8. **Logs and traces**: internal ids only, no phone numbers (spec §8.5). The transcript goes to `outcome_detail` and Langfuse under the retention rule (split doc Q12).
9. **Audio content** (what the traveller said or what was heard) is revealed only per D2.

---

## 12. Latency budget

Target, measured by the audio layer's `latency.eot_to_playback_ms`: **p50 under 1.2 s, p95 under 2 s** on Twilio.

| Step | Budget | How |
|---|---|---|
| Graph overhead (router, state load, checkpoint) | under 50 ms | in-process graph, durability `async`, Redis on the same network |
| Scripted replies (greeting, briefing, repeat, cancel, closing recap) | 0 LLM time | templates in `scripts.py` |
| LLM first token (QA, briefing interruption) | 400-600 ms | one call per turn, short prompt, facts inline, no lookup tool, `reasoning_effort="none"` |
| Hand-off in one run (greeting to briefing) | no extra wait | the first briefing segment is scripted, so it starts right after the confirm |
| TTS first audio | per the audio layer bake-off | streaming from the first sentence |

Most turns on this call are scripted, so the average should beat the check-in call.

---

## 13. Outcome of the call

On `ENDED`, the graph sets one `ContactCallResult`, the effects node writes `contact_called` with it, and escalation execution decides the next step (split doc §5.8, Q9).

| Result | When | Next step (proposed) |
|---|---|---|
| `committed` | an action recorded (`going_to_location`, `calling_traveller`, `calling_police`, ...) | stop calling contacts; follow-up SMS per D7 |
| `acknowledged_no_action` | briefing fully heard, no action given | try the next contact too |
| `declined` | `request_next_contact` or "stop calling" | next contact |
| `not_available` | someone else answered | next contact, maybe retry this one later |
| `wrong_person` | wrong number | next contact; flag the number for the traveller |
| `voicemail` | AMD or transcript | next contact |
| `no_answer` | silence give-up before confirmation, or Twilio no-answer | next contact |
| `hung_up_before_briefing` | `call_ended` in greeting, or before cursor reached segment 3 | next contact |
| `hung_up_after_briefing` | `call_ended` after the location was heard | treat as `acknowledged_no_action` |
| `cancelled_safe` | traveller marked safe mid-call | stop |
| `failed` | provider failure | escalation retries |

The event `detail` carries: `contact_action`, `confirm_method`, `briefing_cursor`, `unanswered`, `repeats`, and a short transcript snippet.

---

## 14. Changes needed in the audio layer

Small, and all behind the `contact_alert` preset or new optional methods.

| # | Change | Why |
|---|---|---|
| A1 | `contact_alert` preset: `emergency_phrases=()` and no safe word | The contact saying "danger" or "help" must not trigger the traveller's emergency path (§8). |
| A2 | `AudioProcessing.pause_silence(seconds)` | "Hold on" must not get "Are you there?" after 6 s. Settings are frozen per call, so this is a runtime method, not a setting. |
| A3 | `greet()` hook so the agent's first scripted line follows the fixed greeting with no LLM turn | The greeting agent asks "Am I speaking with ...?" right after the preset greeting. |
| A4 | Optional voicemail message (decision D6) | Today voicemail ends the call with no goodbye. If D6 says leave a message, the audio layer needs a "speak then end" path on AMD. |
| A5 | DTMF passthrough (optional) | Pipecat has a DTMF aggregator; forward digits as `AgentEventFrame`s for noisy lines. |
| A6 | `contact_alert` keyterms: traveller's name, contact's name, places in the journey | Better STT on names and street names. `keyterms` already exists. |

---

## 15. Testing

| Level | What | How |
|---|---|---|
| Pure facts | `build_incident_facts` from sample `call-context` payloads, missing fields, old and estimated locations | pytest, no I/O |
| Scripts | Each template branch reads correctly (reason types, with or without location, cancel) | snapshot tests of the text |
| Graph, per agent | Every row of every edge-case table in §7 is one test: inbox in, expected phase, speech and effects out | `graph.ainvoke` with `InMemorySaver` and a fake chat model that returns set tool calls |
| Graph, whole calls | Scripted transcripts: happy path, barge-in mid-briefing, hold, wrong person, decline, hang-up at each phase, traveller safe mid-call | the same harness, many turns per `thread_id` |
| Safety | Model outputs that claim police, guess locations or give medical advice are blocked by the post-check | fake model returns the bad text |
| Pipecat glue | `LangGraphLLMService` streams text frames, closes the response on cancel, skips speculative frames, runs `AgentEventFrame`s in order | push real frames through the processor, as the audio layer's glue tests do |
| LLM evals | Q&A answers stay inside the facts; tool choice on 50+ contact replies | real `gpt-6-luna`, scored in Langfuse |
| End to end | Browser harness with `contact_alert`, then a real Twilio call to a test phone | `example_browser.py` pattern |

---

## 16. Build order

| Step | Deliverable | Done when |
|---|---|---|
| M1 | `state.py`, `facts.py`, `scripts.py` | facts and script tests pass |
| M2 | `graph.py` with router, scripted greeting and briefing, closing; QA as a stub | whole-call tests pass with no LLM |
| M3 | QA node with `gpt-6-luna`, tools, post-check | per-agent tests pass with the fake model; first evals run |
| M4 | `LangGraphLLMService` + `AgentEventFrame` in the audio layer's browser harness | a browser call goes through all four agents; barge-in resumes the briefing |
| M5 | Audio layer changes A1 to A3, effects through the write-back client, `contact_called` event | events show on the dashboard |
| M6 | Twilio `contact_alert` call from escalation execution, Redis checkpointer. **Built** except the checkpointer: `server.py`, `dialer/escalate.py` | real phone test; latency inside §12 |

---

## 17. Open decisions

| # | Decision | Options | Suggested default |
|---|---|---|---|
| D1 | Can the bot connect the contact to the police or to the traveller? | Inform only / warm transfer to traveller / dial emergency services | **Inform only** for v1, with "call 112". Warm transfer to the traveller in iteration 4 (Twilio `<Dial>`, split doc §5.6). Never auto-dial police. |
| D2 | How much of what was said or heard on the traveller's call does the bot reveal? | Nothing / the reason only ("she asked for help") / a short quote | **The reason only.** A quote can mislead and is personal data. |
| D3 | How many contacts, in what order, and when to stop? | One / all by `priority` until one commits / in parallel | **By `priority`, one at a time, stop at the first `committed`**; split doc Q9. |
| D4 | Languages at launch? | English / English + Hindi / match the contact | **English** for v1, matching the audio layer. Contacts have `preferred_language` for iteration 5; the scripts are in one file to make that easy. |
| D5 | Tell a contact who else is responding? | Yes / no | **Yes, first name and action only**, so two people don't assume the other is going. |
| D6 | Leave a voicemail? | No message / short message without details | **Short message without details**: "This is NightShift with an urgent safety alert for you. Please check your texts." Needs audio change A4. |
| D7 | Follow-up texts after the call? | None / on any journey change / timed | **On any journey change** (marked safe, new location) until the journey closes. |
| D8 | Pronouns in the script | Always the name / a pronoun field on the profile | **Name first, pronoun only if the profile sets one.** |

---

## 18. Sources

Checked on 2026-12-21.

- Pipecat 1.19.0 source (installed and read): `LLMService.process_frame` and `_handle_interruptions`, `OpenAILLMService.process_frame` (start frame, metrics, end frame), `FrameProcessor._start_interruption` (cancels the process task), `LLMContextFrame.speculation`, `UserTurnResponseCancelFrame`, `PipelineWorker.queue_frame`, `DTMFAggregator`.
- LangGraph 1.3.5 (installed): `astream(stream_mode=[...], durability=...)`, `Command(update, goto)`, `get_stream_writer`, `InMemorySaver`, `aupdate_state`. `langgraph-checkpoint-redis` 0.7.0: `AsyncRedisSaver` with a TTL config.
- NVIDIA voice agent example, `langgraph_llm_service.py`: https://huggingface.co/spaces/nvidia/voice-agent-examples/raw/main/examples/voice_agent_webrtc_langgraph/langgraph_llm_service.py
- Pipecat Flows introduction: https://docs.pipecat.ai/pipecat/flows/introduction
- LangGraph persistence: https://docs.langchain.com/oss/python/langgraph/persistence
- NightShift docs: `voice-service/audio/Audio-Processing-Layer.md` (§0, §5, §8 to §11, §14, §15), `docs/NightShift-Microservice-Split.md` (§5.4 to §5.10, §6.3, §8), `NightShift-WebApp-Build-Spec.md` (§4.1, §7, §9), `docs/NightShift-Tech-Stack.md` (§2.2, §3.2).
