# NightShift voice service: Audio Processing Layer

English only for now. Multilingual, Hindi and Hinglish are out of scope for this version.

**Code:** `voice-service/audio/`

| File | What it holds |
|---|---|
| `settings/` | `AudioSettings` (`audio.py`), call-purpose and speech-profile presets (`presets.py`), default word lists (`words.py`). No Pipecat |
| `logic/` | Pure decisions, no Pipecat: `text.py`, `emergency.py`, `echo.py`, `decision.py`, `caller.py`, `silence.py`, `latency.py` |
| `pipeline/layer.py` | `AudioProcessing` (the layer): state and event wiring. Its methods are split into `builders.py` (the Pipecat pieces) and `control.py` (greet, say, emergency, silence, end of call) |
| `pipeline/` (rest) | `hooks.py` (`AudioHooks`), `state.py`, `turn.py`, `stt.py`, `guard.py`, `observer.py`, `sessionlog.py` |
| `example_browser.py` | A runnable browser test harness (SmallWebRTC, `http://localhost:7860/client`) |
| `tests/` | 73 tests: the pure logic, the settings, and glue tests that push real frames through Pipecat processors |

Checked against **pipecat-ai 1.19.0**, which has the same API as `bot.py`: `PipelineWorker`, `WorkerRunner`, `pipecat.turns`, `AssemblyAISTTService.Settings`. Run the tests with `pip install -r requirements.txt && python -m pytest -q tests`.

---

## 0. Where the layer sits

The four layers are **logical layers inside one Pipecat pipeline**, not network hops:

```
transport  <->  audio processing  <->  agent processing  <->  context layer
```

- **Transport** moves audio frames. That is the browser over SmallWebRTC, or Twilio Media Streams through `TwilioFrameSerializer`.
- **Audio processing** (this layer) covers everything between raw audio and text: STT, turn taking, interruptions, backchannels, emergency words, silence, voicemail, TTS, latency, and the start and end of the call.
- **Agent processing** owns the LLM, the prompt, the tools and the conversation flow. It is a LangGraph graph: [`Agent-Processing-Layer.md`](../../docs/Agent-Processing-Layer.md).
- **Context layer** is the web app's `call-context` (journey, user, contacts, call purpose). It never touches audio.

The agent builds an `AudioSettings` from the context layer at call start and hands it to `AudioProcessing`. The audio layer then gives the agent a small interface: state it can read (bot speaking, played words, emergency flag), hooks (`on_call_start`, `on_user_turn`, `on_interrupt`, `on_emergency`, `on_silence`, `on_voicemail`, `on_turn_metrics`, `on_error`, `on_call_end`) and actions (`say`, `end_call`, `pause_silence`, `on_amd_result`, `clear_emergency`).

### 0.1 Full audio pipeline

```mermaid
flowchart TB
    CTX["Context layer: call-context"] -- "AudioSettings.for_call()" --> SET["AudioSettings"]
    SET -.-> AUDIO

    TIN["transport.input()<br/>browser 16 kHz or Twilio 8 kHz mu-law"]
    subgraph AUDIO["Audio processing layer"]
        direction TB
        NF["noise filter, optional<br/>RNNoise or Krisp"]
        STT["TurnSafeSTT<br/>AssemblyAI streaming + end of turn"]
        G["AudioGuard<br/>emergency, voicemail, wrong person, line energy"]
        NF --> STT --> G
    end
    subgraph AGENT["Agent layer"]
        direction TB
        UAGG["user aggregator<br/>holds TranscriptTurnStartStrategy<br/>and the idle timer"]
        LLM["LLM + tools"]
        UAGG --> LLM
    end
    TTS["AssemblyAI TTS at out_rate<br/>audio layer"]
    TOUT["transport.output()<br/>plays audio; Twilio hangs up on EndFrame"]
    AAGG["assistant aggregator<br/>after output: saves only played words"]
    OBS["TraceObserver<br/>trace, latency, played words"]

    TIN --> NF
    G --> UAGG
    LLM --> TTS --> TOUT --> AAGG
    G -. "on_emergency, on_voicemail" .-> HOOKS["AudioHooks to the agent"]
    OBS -. "on_interrupt, on_turn_metrics" .-> HOOKS
    UAGG -. "on_user_turn_idle -> SilenceMonitor -> on_silence" .-> HOOKS
```

The pipeline, in code (see `example_browser.py`):

```python
audio = AudioProcessing(AudioSettings.for_call(call_context), hooks=AudioHooks(on_emergency=...))
user_agg, assistant_agg = LLMContextAggregatorPair(context, user_params=audio.user_aggregator_params())
pipeline = Pipeline(
    [
        transport.input(),
        *audio.input_processors(),  # STT, AudioGuard
        user_agg,
        llm,  # agent layer
        *audio.output_processors(),  # TTS
        transport.output(),
        assistant_agg,
    ]
)
worker = PipelineWorker(pipeline, params=audio.pipeline_params(), observers=[audio.observer(transport.output())])
audio.attach(
    worker=worker, transport=transport, user_aggregator=user_agg, assistant_aggregator=assistant_agg, context=context
)
```

---

## 1. Dynamic settings (`AudioSettings`)

**What "dynamic settings" means.** `bot.py` hard-coded its tuning values: the STT model and mode, `min_turn_silence` (only as a comment), the backchannel list, the TTS voice, the sample rate and the greeting. Under dynamic settings, each of those values and every new one (emergency words, safe word, silence timeouts, voicemail phrases, call length) becomes a field of **one `AudioSettings` object**. That object is **built once at call start from the call context**, so it can change **per user** (speech profile, safe word, name) and **per call purpose** (check-in, SOS, contact alert). Anything the context leaves out falls back to a default. The values don't change during the call. The object is frozen, and `with_changes()` returns a copy.

**How it works.** `AudioSettings.for_call(call_context, **overrides)` layers its values from lowest to highest:

```mermaid
flowchart LR
    D["1. field defaults<br/>same as bot.py"] --> P["2. call purpose preset<br/>checkin, sos,<br/>contact_alert, browser_test"]
    P --> S["3. speech profile preset<br/>normal, hesitant"]
    S --> SOS{"purpose is sos?"}
    SOS -- "yes" --> R["re-apply SOS preset:<br/>speed wins"]
    SOS -- "no" --> U
    R --> U["4. per-user / per-call<br/>call_context.audio"]
    U --> O["5. overrides argument"]
    O --> V["validate:<br/>Twilio must be 8 kHz,<br/>unknown keys rejected"]
    V --> AS(["AudioSettings, frozen"])
```

**Where it fits.** The agent asks the context layer for `GET /journeys/{id}/call-context`, which can carry a new optional `audio` block, `speech_profile` and `safe_word`. It then calls `AudioSettings.for_call(...)` and passes the result to `AudioProcessing`. `summary()` gives a version that is safe to log, with no names and no safe word.

**Config (main fields):**

| Group | Fields | Default (bot.py value where it had one) |
|---|---|---|
| Identity | `call_purpose`, `transport`, `call_id`, `user_first_name` | `browser_test`, `webrtc` |
| Rates | `audio_in_sample_rate`, `audio_out_sample_rate` (None means set by the transport) | browser 16000/24000, Twilio 8000/8000 |
| STT | `stt_model`, `stt_mode`, `min_turn_silence_ms`, `max_turn_silence_ms`, `end_of_turn_confidence_threshold`, `keyterms`, `voice_focus`, `user_turn_stop_timeout_s` | `assemblyai-stt-3-7-realtime-agent`, `balanced`, server default |
| TTS | `tts_model`, `tts_voice` | provider default |
| Turn taking | `backchannels`, `interrupt_phrases`, `emergency_phrases`, `safe_word`, `emergency_on_interim`, `echo_guard`, `echo_overlap_threshold` | bot.py list; see §5 |
| Silence | `silence_prompt_after_s`, `max_silence_prompts`, `silence_prompt_texts`, `silence_is_emergency`, `live_line_peak_pct` | 8 s, 2 prompts |
| Caller check | `voicemail_phrases`, `wrong_person_phrases`, `voicemail_window_s` | 20 s |
| Greeting/end | `greeting_mode` (`llm`/`fixed`), `greeting_instruction`, `greeting_text`, `goodbye_text`, `max_call_duration_s`, `failure_text` | `llm`, "Greet the user briefly." |
| Other | `noise_filter`, `stt_reconnect_on_error`, `trace_mic` | `none`, on, on |

**Presets** (starting points to tune on real calls):

| | checkin | sos | contact_alert | hesitant profile |
|---|---|---|---|---|
| transport | twilio | twilio | twilio | |
| stt_mode | balanced | **min_latency** | balanced | max_accuracy (not on SOS) |
| min_turn_silence_ms | 300 | 200 | 300 | 500 (400 on SOS) |
| silence prompt after | 8 s | 5 s | 6 s | 12 s (not on SOS) |
| prompts before give-up | 2 | 1 | 1 | |
| silence counts as emergency | no | **yes** | no | |
| greeting | fixed | fixed | fixed | |
| max call | 5 min | 15 min | 5 min | |

**Edge cases.** A typo in `audio` (for example `silense_prompt_after_s`) raises `ValueError` instead of being ignored. Twilio with a rate other than 8 kHz is rejected. An unknown purpose or profile is rejected. The user's first name is added to the STT `keyterms` automatically.

**Status:** new. bot.py had only hard-coded values.

---

## 2. Phone audio at 8 kHz and sample rates

**Purpose.** Run the whole pipeline at the phone line's rate, so nothing is resampled and no quality is lost.

**How it works.** `settings.in_rate` and `out_rate` resolve to 8000/8000 on Twilio and 16000/24000 in the browser. `pipeline_params()` sets `PipelineParams(audio_in_sample_rate, audio_out_sample_rate)`. `build_stt()` passes `sample_rate=in_rate` to AssemblyAI (it accepts 8 kHz `pcm_s16le`). `build_tts()` passes `sample_rate=out_rate` explicitly, because some TTS services ignore the pipeline rate. `transport_params()` returns factories for `create_transport`: `"webrtc"` and `"twilio"`. For Twilio, Pipecat's runner builds the `TwilioFrameSerializer`, which decodes and encodes mu-law (8 kHz in and out by default in 1.19) and hangs up on `EndFrame` using `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN`.

```mermaid
flowchart LR
    PH["phone line<br/>8 kHz mu-law"] --> SER["TwilioFrameSerializer<br/>mu-law -> PCM16 8 kHz"]
    SER --> STT["AssemblyAI STT<br/>sample_rate 8000"]
    TTS["AssemblyAI TTS<br/>sample_rate 8000"] --> SER2["TwilioFrameSerializer<br/>PCM16 -> mu-law"]
    SER2 --> PH2["phone line"]
    PP["PipelineParams<br/>in 8000, out 8000"] -.-> STT
    PP -.-> TTS
```

**Edge cases.** Phone-band audio lowers STT accuracy, so re-run the STT and TTS bake-off on real calls (stack §3.1). The browser test does not reproduce 8 kHz. To hear phone quality in the browser, set `audio: {audio_in_sample_rate: 8000, audio_out_sample_rate: 8000}`. Silero VAD supports only 8 and 16 kHz, but we don't use VAD for turns (§3).

**Status:** new (the gap).

---

## 3. Turn-safe STT and AssemblyAI end of turn

**Purpose.** Decide that the user has finished from what they said, not only from silence, and never lose the sentence that interrupted the bot.

**How it works.** `TurnSafeSTT` subclasses `AssemblyAISTTService` with `vad_force_turn_endpoint=False`, so AssemblyAI's turn model decides the end of the turn. The stop strategy is `ExternalUserTurnStopStrategy`: the turn ends when AssemblyAI proposes it. `push_frame` marks `TranscriptionFrame` and `ProposedUserStoppedSpeakingFrame` as `interruptible=False`. Because the turn starts on the transcript, the interruption it causes would otherwise flush the rest of that sentence, or the stop signal, from the queue. Losing the signal leaves the turn open, and then the user can't interrupt again. It also logs `[STT]` speech start, partial and final, with end-of-turn confidence.

**Config.** `stt_model`, `stt_mode`, `min_turn_silence_ms`, `max_turn_silence_ms`, `end_of_turn_confidence_threshold`, `keyterms`, `voice_focus`, `user_turn_stop_timeout_s` (the aggregator's safety timeout when no stop signal arrives).

**Edge cases.** If the stop signal never arrives, `on_user_turn_stop_timeout` closes the turn after `user_turn_stop_timeout_s` and logs it. `mode` and `min_turn_silence` only apply to U3 Pro and realtime-agent models. On other models AssemblyAI rejects `mode`.

**Status:** from bot.py. The values are now settings.

---

## 4. Transcript-based turn start and backchannel filtering

**Purpose.** Coughs, noise and "uh-huh" must not cut the bot off. Real words must.

**How it works.** `TranscriptTurnStartStrategy` runs inside the user aggregator and calls `classifiers.decide_utterance()` on every partial and final transcript. The order of the rules is the safety rule:

```mermaid
flowchart TB
    T["transcript<br/>partial or final"] --> E{"empty?"}
    E -- "yes" --> X["EMPTY: nothing"]
    E -- "no" --> EM{"emergency phrase<br/>or safe word?"}
    EM -- "yes" --> R1["EMERGENCY:<br/>start turn, interrupt,<br/>flag, hook"]
    EM -- "no" --> FI{"stop / wait /<br/>hold on / no?"}
    FI -- "yes" --> R2["FORCE_INTERRUPT:<br/>start turn"]
    FI -- "no" --> BS{"bot speaking?"}
    BS -- "no" --> R5["START_TURN"]
    BS -- "yes" --> EC{"mostly the bot's<br/>own words?"}
    EC -- "yes" --> R3["IGNORE_ECHO:<br/>reset aggregation"]
    EC -- "no" --> BC{"only backchannel<br/>words?"}
    BC -- "yes" --> R4["IGNORE_BACKCHANNEL:<br/>reset aggregation"]
    BC -- "no" --> R5
```

Ignored text is dropped with `trigger_reset_aggregation()`, so it isn't glued onto the user's next turn. While the bot is quiet, any word starts a turn, even "um" (bot.py's rule).

**Config.** `backchannels` (bot.py's list: ah, cool, er, gotcha, great, hmm, mhm, mm, mmhmm, mmm, nice, oh, ok, okay, right, sure, uh, uhhuh, um, yeah, yep), `interrupt_phrases`.

**Edge cases.** "yes", "no", "stop" and "wait" are left out of the backchannels on purpose. "uh-huh" and "mm-hmm" are matched with their hyphens removed, as in bot.py. "okay help" is an emergency, not a backchannel.

**Status:** from bot.py. The word lists are now settings, and the emergency and echo rules are new.

### 4.1 Interruption sequence

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant STT as TurnSafeSTT
    participant G as AudioGuard
    participant TS as TurnStartStrategy
    participant AG as Agent layer
    participant TTS as TTS
    participant OUT as transport.output
    participant OBS as TraceObserver

    OUT->>OBS: BotStartedSpeakingFrame
    Note over OUT: bot is talking
    U->>STT: "uh-huh"
    STT->>G: Interim "uh-huh"
    G->>TS: passes through
    TS->>TS: IGNORE_BACKCHANNEL, reset aggregation
    Note over OUT: bot keeps talking
    U->>STT: "wait, I missed my stop"
    STT->>G: Interim "wait"
    G->>TS: passes through
    TS->>AG: report_user_turn_started
    AG-->>TTS: InterruptionFrame
    TTS-->>OUT: InterruptionFrame, audio flushed
    OBS->>AG: on_interrupt(words played so far)
    OUT->>OBS: BotStoppedSpeakingFrame, words saved
    STT->>AG: Final "wait, I missed my stop", non-interruptible
    STT->>AG: ProposedUserStopped, non-interruptible
    AG->>AG: user turn ends, LLM runs
```

---

## 5. Emergency words and the emergency flag

**Purpose.** "help", "I'm not safe", "someone is following me" or the user's safe word must stop the bot at once and reach the agent **without waiting for the end of the turn**.

**How it works.** `AudioGuard` sits right after STT and checks every transcript, **partials included** (`emergency_on_interim=True`). On a match it:
1. broadcasts an `InterruptionFrame` if the bot is talking (the turn-start strategy also starts the turn),
2. sets `state.emergency` (the first match; all matches are kept in `state.emergency_events`) and so `state.emergency_flag`,
3. fires `hooks.on_emergency(EmergencyMatch)` as its own task.

The rule: **emergencies don't wait for the end of the turn.** The hook fires on the first partial that holds the phrase, usually a few hundred ms after the word is spoken. AssemblyAI's end of turn may come a second or more later. The agent can start escalation (SOS write-back, contact SMS) in parallel. The LLM's spoken reply still follows the normal turn end, so it hears the full sentence.

```mermaid
sequenceDiagram
    participant U as User
    participant STT as STT
    participant G as AudioGuard
    participant AG as Agent layer
    participant ESC as Escalation, voice service
    U->>STT: "help, someone is..."
    STT->>G: Interim "help"
    G->>G: match "help", set emergency flag
    G-->>AG: InterruptionFrame if bot talking
    G->>AG: on_emergency(match, is_final=False)
    AG->>ESC: start SOS path now
    STT->>G: Final "help, someone is following me"
    G->>G: new text, so reported again with is_final=True
    STT->>AG: end of turn, LLM answers calmly
```

Matching (`classifiers.find_phrase`) works on word boundaries, tries the longest phrases first, and has a **negation guard**: a match is skipped when "not", "don't", "never", "didn't" or "doesn't" appears in the three words before it, unless the phrase includes the negation itself. So "I don't need help" and "I'm not in danger" are not emergencies, while "I'm not safe" and "I don't feel safe" are. "no" is deliberately not a negation: "no, help!" counts.

**Config.** `emergency_phrases` (28 defaults), `safe_word` (per user, private), `emergency_on_interim`.

**Edge cases.**
- False positives: "can you help me with my route" matches "help". This is on purpose, because a missed emergency costs far more than a false one. The agent confirms ("Are you safe right now?") and calls `clear_emergency()` if it was a false alarm.
- A partial "help" can turn into the final "helpful". The event carries `is_final=False`, so the agent can wait for the final if it wants.
- Repeated partials of the same text are reported once.
- The safe word is never logged in `summary()`. It does appear in the transcript log line, so treat logs as sensitive.

**Status:** new.

---

## 6. Echo and noise handling

**Purpose.** Stop the bot's own voice and background noise from being taken as the user.

**What the stack already gives us:**

| Source | What it does | Where |
|---|---|---|
| Phone handset / carrier | Acoustic echo cancellation on the handset; line echo cancellers in the network | Twilio PSTN calls |
| Browser WebRTC | `getUserMedia` echo cancellation, noise suppression and auto gain, on by default | browser test page |
| AssemblyAI | Turn model ignores non-speech; `voice_focus` (near-field/far-field) suppresses background voices on U3 Pro | `voice_focus` setting |
| Pipecat | Input filters: `RNNoiseFilter`, `KrispVivaFilter`, `KoalaFilter`, `AICFilter` through `audio_in_filter` | `noise_filter` setting |
| bot.py design | Turns start on **words**, not VAD, so coughs, traffic and taps never interrupt | §4 |

**What we add.** `looks_like_echo()`: while the bot is talking, a transcript of 3 or more words that is at least 80% made of words the bot is playing right now is dropped as echo. This covers speakerphone leakage that the handset's echo cancellation misses. It never hides an emergency (that rule runs first), and never drops short replies.

**What's left (risks).** Pipecat has no acoustic echo canceller of its own, so a loud speakerphone in a car can still leak into the call. Krisp needs a licence, and RNNoise needs `pyrnnoise`. If either is missing, `build_noise_filter()` logs a warning and the call runs without a filter. Noise filters can hurt STT at 8 kHz, so test them before turning them on.

```mermaid
flowchart LR
    MIC["mic / phone"] --> AEC["handset or browser AEC<br/>outside Pipecat"]
    AEC --> NF{"noise_filter"}
    NF -- "none" --> STT
    NF -- "rnnoise / krisp" --> F["Pipecat audio_in_filter"] --> STT["AssemblyAI<br/>voice_focus optional"]
    STT --> EG{"echo guard:<br/>mostly bot's words?"}
    EG -- "yes" --> DROP["ignore"]
    EG -- "no" --> TURN["turn logic"]
```

**Status:** new. bot.py relied on the browser.

---

## 7. Tuning for hesitant or stressed speech

**Purpose.** Someone frightened, out of breath or unsure pauses mid-sentence. The bot must not take the turn during that pause.

**How it works.** `speech_profile: "hesitant"` on the user's profile sets `min_turn_silence_ms=500`, `stt_mode="max_accuracy"` and `silence_prompt_after_s=12`. On SOS calls, speed wins: the mode stays `min_latency`, the prompt stays at 5 s, and only `min_turn_silence` goes up to 400. Per-user `audio` overrides can fine-tune any value. bot.py's tip applies here: if the agent cuts people off mid-thought, raise `min_turn_silence`.

```mermaid
flowchart LR
    CTX["call-context<br/>speech_profile"] --> Q{"profile"}
    Q -- "normal" --> N["purpose preset values"]
    Q -- "hesitant" --> H["min_turn_silence 500<br/>max_accuracy<br/>prompt after 12 s"]
    H --> S{"SOS call?"}
    S -- "yes" --> HS["min_latency kept<br/>prompt 5 s<br/>min_turn_silence 400"]
    S -- "no" --> H2["use hesitant values"]
```

**Edge cases.** A longer `min_turn_silence` adds about that much delay to every reply. A per-call adaptive value (raise it after the user is cut off twice) is an open question.

**Status:** new. bot.py had it only as a comment.

---

## 8. Silence handling

**Purpose.** Notice a caller who stops talking, prompt them ("Are you there?"), and when nobody answers, end the call with an outcome that says whether this looks like an **emergency** (someone is there but not answering) or a **missed call** (nobody is there).

**How it works.** Pipecat's idle controller, set through `user_aggregator_params()` (`user_idle_timeout=silence_prompt_after_s`, `user_idle_on_client_connected=True`), starts timing when the bot stops speaking and fires `on_user_turn_idle` once. `handle_silence()` asks the pure `SilenceMonitor` what to do. A prompt is spoken with `TTSSpeakFrame`. The bot speaking again restarts Pipecat's timer, so the next silence fires again. Real speech seen by `AudioGuard` resets the count. `AudioGuard` also feeds the mic peak level, so the monitor knows whether the line carried any sound.

```mermaid
stateDiagram-v2
    [*] --> LISTENING
    LISTENING --> PROMPTED: idle timeout / say prompt 1
    PROMPTED --> PROMPTED: idle timeout, prompts left / say next prompt
    PROMPTED --> LISTENING: user speaks / reset count
    PROMPTED --> NO_RESPONSE: idle timeout, no prompts left
    LISTENING --> NO_RESPONSE: idle timeout, max_prompts is 0
    NO_RESPONSE --> ENDED: end_call without goodbye
    LISTENING --> ENDED: call ends
    PROMPTED --> ENDED: call ends
    ENDED --> [*]

    state NO_RESPONSE {
        [*] --> decide
        decide --> POSSIBLE_EMERGENCY: SOS call
        decide --> MISSED_CALL: AMD said machine
        decide --> POSSIBLE_EMERGENCY: user spoke earlier
        decide --> POSSIBLE_EMERGENCY: line had sound
        decide --> MISSED_CALL: dead air, never spoke
    }
```

Give-up rules, in order: (1) `silence_is_emergency` (SOS) gives a possible emergency. (2) AMD said machine gives a missed call. (3) The user spoke earlier, then went silent, gives a possible emergency. (4) The line carried sound (`live_line_peak_pct`, default 2%) but the user never spoke gives a possible emergency. (5) Otherwise it's a missed call. `on_silence` fires for every prompt and for the give-up, so the agent and voice service can map the outcome onto the check-in result and escalation.

**Config.** `silence_prompt_after_s`, `max_silence_prompts`, `silence_prompt_texts`, `silence_is_emergency`, `live_line_peak_pct`.

**Edge cases.** The timer is held while a user turn is open, so a long sentence isn't counted as silence. A slow LLM or tool call is not silence: Pipecat reports background work separately as `on_user_waiting`. The line-energy rule can be fooled by a TV in the room. That's acceptable, because it errs towards escalation.

**Status:** new.

---

## 9. Voicemail and wrong-person detection

**Purpose.** Never read journey details to a voicemail box or a stranger.

**How it works.**
- **Twilio AMD (source of truth).** A Twilio callback handler, not built yet ([`Outbound-Dialer.md`](../../docs/Outbound-Dialer.md) §4.2), will receive `AnsweredBy` and call `audio.on_amd_result(answered_by)`. `machine_*` and `fax` count as a machine. A machine ends the call with no goodbye and fires `on_voicemail(CallerCheck("voicemail", "amd", ...))`.
- **Transcript check (backup).** `AudioGuard` checks final transcripts against `voicemail_phrases` ("leave a message", "after the tone", "you've reached", and more) **only in the first `voicemail_window_s` seconds and only before the user has spoken**. It checks `wrong_person_phrases` ("wrong number", "no one by that name", and more) at any time.
- It fires once per call. On a voicemail the call ends at once. On a wrong person the agent decides what to say (apologise and end), so there is no automatic hang-up.

```mermaid
flowchart TB
    A["Twilio status callback<br/>AnsweredBy"] --> AMD{"machine_* or fax?"}
    AMD -- "yes" --> VM["voicemail"]
    AMD -- "human / unknown" --> TR
    TR["final transcript"] --> W{"within voicemail window<br/>and user not spoken yet?"}
    W -- "yes" --> VP{"voicemail phrase?"}
    VP -- "yes" --> VM
    VP -- "no" --> WP
    W -- "no" --> WP{"wrong-person phrase?"}
    WP -- "yes" --> WR["wrong_person:<br/>on_voicemail hook,<br/>agent apologises, ends"]
    WP -- "no" --> OK["carry on"]
    VM --> END["on_voicemail hook,<br/>end_call, no goodbye,<br/>check-in outcome no_answer"]
```

**Edge cases.** With async AMD the call connects before the verdict, so the greeting can start playing to a machine. Pipecat's `VoicemailDetector` (LLM classifier plus `TTSGate`, which holds the bot's speech back until it decides) is the upgrade path if keywords miss too often. Its cost is one extra LLM call per call.

**Status:** new. A hook only on our side; the webhook lives in the voice service's call lifecycle (split doc §5.3).

---

## 10. Played-words memory

**Purpose.** Know exactly what the user heard, so after a cut-off the agent doesn't repeat itself or assume the user heard something they didn't.

**How it works.** `TraceObserver` collects `TTSTextFrame` text **as it leaves `transport.output()`**, which means it was actually played, into `state.current_bot_words`. On `BotStoppedSpeakingFrame` it moves them to `state.last_played_words`. On an interruption it fires `on_interrupt(words played so far)`. The assistant aggregator also sits after the output (bot.py's trick), so the LLM context only stores what was spoken, marked `[interrupted]` when cut off.

```mermaid
flowchart LR
    LLM --> TTS --> OUT["transport.output()"]
    OUT -- "TTSTextFrame<br/>leaving output" --> OBS["TraceObserver"]
    OBS --> CUR["state.current_bot_words"]
    CUR -- "BotStopped" --> LAST["state.last_played_words"]
    CUR -- "Interruption" --> HOOK["on_interrupt(words)"]
    OUT --> AAGG["assistant aggregator<br/>saves only what was played"]
```

**Status:** from bot.py, now exposed to the agent.

---

## 11. Greeting on connect

**Purpose.** Speak first, quickly.

**How it works.** On `on_client_connected`, `greet()` runs. With `greeting_mode="llm"` (bot.py) it adds a developer message ("Greet the user briefly.") and queues `LLMRunFrame`. With `"fixed"`, the default for phone calls, it speaks `greeting_text` straight through TTS, which skips the LLM round trip (often 0.5 s or more). The text goes into the context, so the LLM knows it greeted. The max-call-duration timer also starts here.

```mermaid
flowchart LR
    C["on_client_connected"] --> M{"greeting_mode"}
    M -- "fixed" --> F["TTSSpeakFrame greeting_text"]
    M -- "llm" --> L["developer message +<br/>LLMRunFrame"]
    C --> T["start max_call_duration timer"]
```

**Edge cases.** On Twilio with async AMD the greeting may play to a voicemail before AMD answers (§9).

**Status:** from bot.py. The fixed greeting and the per-purpose text are new.

---

## 12. Trace logging and latency metrics

**Purpose.** Readable per-call logs (bot.py's trace) plus numbers per turn for the Langfuse scoreboard.

**How it works.** `session_log()` writes one file per call (`logs/call_<date>_<time>.log`), kept apart from other calls running at the same time. `TraceObserver` writes `[MIC] [STT] [DECIDE] [TURN] [INTERRUPT] [LLM] [TTS] [BOT]` as in bot.py, plus `[EMERGENCY] [SILENCE] [CALLER] [AMD] [CALL] [METRIC]`. `LatencyTracker` measures, per turn, from `UserStoppedSpeakingFrame` to:

| Metric | Measured at |
|---|---|
| `latency.eot_to_first_token_ms` | first `LLMTextFrame` |
| `latency.eot_to_first_audio_ms` | first `TTSAudioRawFrame` |
| `latency.eot_to_playback_ms` | `BotStartedSpeakingFrame` (what the user hears) |
| `interrupted` | the turn was cut off before playback |

Each turn emits one JSON log line, `[METRIC] {...}`, with `trace_attributes()` (call_id, call_type, transport, providers, language; internal ids only, no phone numbers), and calls `on_turn_metrics(TurnLatency)`. For Langfuse, pass `**audio.worker_kwargs()` to `PipelineWorker` (`enable_tracing=True`, `conversation_id`, `additional_span_attributes`) after `setup_tracing()` with an OTLP exporter pointed at Langfuse. Pipecat then sends per-service TTFB spans. Our end-to-end numbers can be attached as Langfuse scores from the `on_turn_metrics` hook.

```mermaid
sequenceDiagram
    participant AG as user aggregator
    participant LLM as LLM
    participant TTS as TTS
    participant OUT as output
    participant OBS as TraceObserver
    AG->>OBS: UserStoppedSpeaking, t0
    LLM->>OBS: first LLMTextFrame, first_token = t1 - t0
    TTS->>OBS: first TTSAudioRawFrame, first_audio = t2 - t0
    OUT->>OBS: BotStartedSpeaking, playback = t3 - t0
    OBS->>OBS: METRIC JSON line + on_turn_metrics
```

**Status:** the trace is from bot.py. Structured metrics, hooks and trace attributes are new.

---

## 13. Errors, reconnects and fallback

**Purpose.** A provider hiccup must not drop a safety call.

**How it works.**
- **Reconnect.** The AssemblyAI STT and TTS services are Pipecat websocket services with automatic reconnect and backoff (`reconnect_on_error=True`, from `settings.stt_reconnect_on_error`).
- **Visibility.** `on_connection_error` on STT and TTS is logged and forwarded to `hooks.on_error(service, message)`.
- **Fallback STT (optional).** Pass `fallback_stt_factory` and STT runs in a Pipecat `ServiceSwitcher` with `ServiceSwitcherStrategyFailover`. When the active service reports an error that leaves it unusable, frames go to the backup, and `on_error("stt", "failed over to ...")` fires.
- **Give up cleanly.** `fail_call(message)` speaks `failure_text` (if TTS still works) and ends the call, so the voice service can retry the check-in.
- **Broken hooks** are caught and logged, and never break the call.

```mermaid
flowchart TB
    ERR["STT / TTS error"] --> RC{"recoverable?"}
    RC -- "yes" --> AUTO["Pipecat reconnects<br/>with backoff"]
    RC -- "no, unusable" --> FB{"fallback STT configured?"}
    FB -- "yes" --> SW["ServiceSwitcher failover<br/>on_error hook"]
    FB -- "no" --> FAIL["agent calls fail_call():<br/>apologise, end, voice service retries"]
    ERR --> HOOK["on_error(service, message)"]
```

**Edge cases.** A fallback STT without AssemblyAI's end-of-turn signal would leave turns ending only by the safety timeout. A backup needs its own stop strategy (an open question). There is no automatic TTS fallback yet.

**Status:** new.

---

## 14. Graceful end of call and cleanup

**Purpose.** End calls on purpose (done, voicemail, no response, max length, failure) without cutting off the last sentence, and always tidy up.

**How it works.** `end_call(reason, goodbye=True)` is idempotent. If the STT or TTS provider can no longer work (bad key, repeated failures, no fallback), `fail_call()` ends the call with reason `audio_failure:...`. It sets `state.end_reason`, stops the silence monitor, and queues an optional goodbye `TTSSpeakFrame` followed by `EndFrame`. `EndFrame` flushes queued frames first, so the goodbye plays. On Twilio the serializer then hangs up. On `on_client_disconnected`, `cleanup()` cancels the max-duration timer, fires `on_call_end(reason)`, waits up to 2 s for hooks to finish, logs a summary (reason, emergency flag, silence history), and the worker is cancelled (bot.py).

```mermaid
sequenceDiagram
    participant AG as Agent or AudioProcessing
    participant W as PipelineWorker
    participant TTS as TTS
    participant TW as Twilio serializer
    AG->>W: queue TTSSpeakFrame goodbye, EndFrame
    W->>TTS: goodbye is spoken
    W->>TW: EndFrame
    TW->>TW: hang up via REST
    TW-->>AG: on_client_disconnected
    AG->>AG: cleanup: timers, on_call_end, drain hooks, log
    AG->>W: cancel
```

**Edge cases.** For a warm handoff to a trusted contact, use `TwilioFrameSerializer.InputParams(auto_hang_up=False)` so the next TwiML verb (`<Dial>`) runs (split doc §5.6). This isn't wired yet. A user who hangs up mid-sentence skips `end_call`, and `cleanup()` runs with `reason="client_disconnected"`.

**Status:** cleanup is from bot.py. Graceful end, reasons and the max-duration limit are new.

---

## 15. Interface to the agent layer

```mermaid
classDiagram
    class AudioProcessing {
        +AudioSettings settings
        +AudioState state
        +AudioHooks hooks
        +transport_params()
        +pipeline_params()
        +worker_kwargs()
        +input_processors()
        +output_processors()
        +user_aggregator_params()
        +observer(output)
        +attach(worker, transport, user_aggregator, assistant_aggregator, context)
        +say(text)
        +end_call(reason, goodbye)
        +fail_call(message)
        +on_amd_result(answered_by)
        +clear_emergency()
    }
    class AudioState {
        +bool bot_speaking
        +bool user_turn_open
        +bool user_has_spoken
        +list current_bot_words
        +list last_played_words
        +EmergencyMatch emergency
        +bool emergency_flag
        +CallerCheck caller_check
        +TurnLatency last_turn_latency
        +str end_reason
    }
    class AudioHooks {
        +on_user_turn(text)
        +on_interrupt(words)
        +on_emergency(match)
        +on_silence(action)
        +on_voicemail(result)
        +on_turn_metrics(latency)
        +on_error(service, message)
        +on_call_end(reason)
    }
    class AudioSettings {
        +for_call(call_context)
        +in_rate
        +out_rate
        +summary()
    }
    AudioProcessing --> AudioState
    AudioProcessing --> AudioHooks
    AudioProcessing --> AudioSettings
```

| Direction | Item | When / what |
|---|---|---|
| Agent reads | `state.bot_speaking` | true between BotStarted and BotStopped |
| Agent reads | `state.last_played_words`, `current_bot_words` | what the user actually heard |
| Agent reads | `state.emergency_flag`, `state.emergency` | set on the first emergency phrase, partial or final |
| Hook | `on_user_turn(text)` | final text of each user turn |
| Hook | `on_interrupt(words)` | bot cut off; words played before the cut |
| Hook | `on_emergency(EmergencyMatch)` | at once, before end of turn |
| Hook | `on_call_start()` | connected, greeting queued |
| Hook | `on_silence(SilenceAction)` | each prompt, and the give-up with its outcome |
| Hook | `on_voicemail(CallerCheck)` | voicemail (AMD or transcript) or wrong person |
| Hook | `on_turn_metrics(TurnLatency)` | once per turn |
| Hook | `on_error(service, msg)`, `on_call_end(reason)` | provider trouble, end of call |
| Agent calls | `say(text)`, `end_call(reason)`, `pause_silence(seconds)`, `fail_call(msg)`, `clear_emergency()` | |
| Voice service calls | `on_amd_result(answered_by)` | from the Twilio status callback |

Hooks run as separate tasks, so a slow hook never stalls audio.

---

## 16. bot.py to the new layer

| bot.py piece | Now | Change |
|---|---|---|
| `BACKCHANNELS`, `is_backchannel()` | `AudioSettings.backchannels`, `classifiers.is_backchannel()` | list is per call |
| `BackchannelAwareStartStrategy` | `TranscriptTurnStartStrategy` + `classifiers.decide_utterance()` | adds emergency, force-interrupt, echo rules |
| `turn_strategies()` | `AudioProcessing.build_turn_strategies()` | same strategies |
| `TurnSafeSTT` | `audio_processing.TurnSafeSTT` | same; logger injected |
| `AssemblyAISTTService(... model, mode, vad_force_turn_endpoint=False)` | `AudioProcessing.build_stt()` | values from settings, plus sample rate, keyterms, voice focus, reconnect, failover |
| `AssemblyAITTSService(api_key)` | `AudioProcessing.build_tts()` | voice, model and sample rate from settings |
| `TraceObserver` | `audio_processing.TraceObserver` | adds `LatencyTracker`, `[METRIC]` JSON, played-words state, `on_interrupt` |
| `_since_turn_end` | `classifiers.LatencyTracker` | pure and tested |
| `PLUMBING`, `stage()` | same names (`_stage`) | |
| `session_log()` | `audio_processing.session_log(log_dir, prefix)` | file prefix `call_` |
| `transport_params` (webrtc only) | `AudioProcessing.transport_params()` | adds `twilio` |
| `PipelineParams(enable_metrics...)` | `AudioProcessing.pipeline_params()` + `worker_kwargs()` | sample rates, tracing |
| aggregator event handlers | `AudioProcessing.attach()` | plus idle, hooks |
| `on_client_connected` greeting | `AudioProcessing.greet()` | fixed or LLM |
| `on_client_disconnected` cancel | `AudioProcessing.cleanup()` + cancel | plus timers, hooks, summary |
| `INSTRUCTION`, LLM | not here: agent layer | |

---

## 17. Open questions and risks

| # | Question / risk | Suggestion |
|---|---|---|
| Q1 | **False emergencies** from "help" in ordinary sentences ("help me plan my route"). | Keep high recall. The agent confirms and calls `clear_emergency()`. Measure the false-alarm rate on test calls. |
| Q2 | Should a **possible emergency from silence** escalate at once, or retry the call first? | A product decision for the voice service's escalation policy. Today the layer only reports the outcome. |
| Q3 | **Async AMD**: the greeting can play into a voicemail before the verdict. | Use Twilio's `MachineDetection=DetectMessageEnd` for check-ins, or Pipecat's `TTSGate`/`VoicemailDetector`. Measure the added delay. |
| Q4 | **Fallback STT** has no AssemblyAI end of turn. | Pair the backup with a VAD and smart-turn stop strategy, or accept safety-timeout turn ends during an outage. |
| Q5 | **Speakerphone echo** on PSTN beyond what the echo guard catches. | Test in cars and with speakerphones. Consider Krisp at 8 kHz. |
| Q6 | Preset values (300/500 ms, 8 s/5 s, 2 prompts) are **guesses**. | Tune on the 8 kHz bake-off. Log `[METRIC]` and cut-off counts per preset. |
| Q7 | Adaptive `min_turn_silence` (raise it after two cut-offs) during a call. | AssemblyAI accepts `STTUpdateSettingsFrame` for some fields without reconnecting. Worth a follow-up. |
| Q8 | `call-context` needs new optional fields: `speech_profile`, `safe_word`, `audio`. | Add them to the contract in split doc §6. The safe word is sensitive, so store it hashed or encrypted. |
| R1 | **Transcripts in logs** hold personal safety data, and the safe word appears in `[STT]` lines. | Set log retention (split doc Q12). Consider redacting the safe word in `TurnSafeSTT` logs. |
| R2 | Emergency matching is **English keyword** based. | Fine for English v1. Multilingual needs a classifier, which is out of scope now. |
| R3 | `on_user_turn_idle` fires once per bot utterance. If a prompt fails to play (TTS down), no further idle fires. | The max-call-duration timer is the backstop. `fail_call()` on TTS errors. |
| R4 | The glue tests push frames through real Pipecat processors, but not the live AssemblyAI path. It has worked in a full browser call (25 Dec 2026), not yet at 8 kHz on a phone. | Place a real call with `voice-service/phone.py` ([`Outbound-Dialer.md`](../../docs/Outbound-Dialer.md) §2.1). |

---

## 18. How to run

```bash
cd voice-service/audio
pip install -r requirements.txt
cp .env.example .env               # ASSEMBLYAI_API_KEY, OPENAI_API_KEY
python -m pytest -q tests          # 73 tests, a few seconds, no keys needed
python example_browser.py          # open http://localhost:7860/client
CALL_PURPOSE=sos SPEECH_PROFILE=hesitant SAFE_WORD=pineapple python example_browser.py
```
