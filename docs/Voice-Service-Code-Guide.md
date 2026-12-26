# NightShift voice service: code guide

This guide explains how the code in `voice-service/` is laid out, what each file does, and how the parts work together. It describes the code on branch `voice-campaign` (27 Dec 2026).

**How to read it**

- **New to the code?** Read sections 1 to 4. They give you the whole picture.
- **About to change something?** Go to [section 13](#13-where-to-make-a-change), then read the section it points to.
- **Looking for things to fix?** See [section 14](#14-gaps-and-surprises-found-in-the-code).

**Contents**

1. [What the service does](#1-what-the-service-does)
2. [Folder layout](#2-folder-layout)
3. [One call: `call.py`](#3-one-call-callpy)
4. [One turn of conversation](#4-one-turn-of-conversation)
5. [Transport layer](#5-transport-layer)
6. [Audio layer](#6-audio-layer-audio)
7. [Agent layer: shared parts](#7-agent-layer-shared-parts-agent)
8. [The contact alert conversation](#8-the-contact-alert-conversation)
9. [The check-in conversation](#9-the-check-in-conversation)
10. [Dialer](#10-dialer-dialer-and-serverpy)
11. [Running it and settings](#11-running-it-and-settings)
12. [Tests, evals and logs](#12-tests-evals-and-logs)
13. [Where to make a change](#13-where-to-make-a-change)
14. [Gaps and surprises found in the code](#14-gaps-and-surprises-found-in-the-code)
15. [Glossary](#15-glossary)

---

## 1. What the service does

It makes two kinds of phone call:

| Call | Who answers | Purpose | Class |
|---|---|---|---|
| **Check-in** | The traveller | Ask "Are you okay?" and record the answer | `CheckInCall` |
| **Contact alert** | The trusted contact | Explain what happened, answer questions, and ask what they will do | `ContactCall` |

A check-in starts when it is due. A contact alert starts when the traveller misses every attempt, asks for help on a check-in, or presses SOS in the app. The contact also gets a text message.

The voice service owns no journey data. The web app (`web-service/`) does. The two talk in two ways:

- **Web app to voice service:** events on Redis Streams, such as "this check-in is due".
- **Voice service to web app:** HTTP requests to the internal API, to read a journey and write results.

```mermaid
flowchart LR
    subgraph web["web-service"]
        PG[("Postgres<br/>journeys, check-ins")]
        API["Internal API<br/>/internal/v1"]
        RELAY["Outbox relay"]
        PG --- API
        PG --> RELAY
    end
    REDIS[("Redis<br/>events + dial records")]
    subgraph voice["voice-service"]
        SERVER["server.py + dialer/<br/>decides whom to call"]
        CALL["call.py<br/>one conversation"]
        SERVER --> CALL
    end
    TW["Twilio"]
    PHONE["Traveller or contact"]
    AI["AssemblyAI: speech<br/>OpenAI: language model"]

    RELAY -- "check-in due, SOS,<br/>journey changed" --> REDIS
    REDIS <--> SERVER
    SERVER <-- "read journey,<br/>write results" --> API
    SERVER -- "place call, send text" --> TW
    TW <--> PHONE
    TW <-- "live audio" --> CALL
    CALL <--> AI
```

### The main safety ideas

These rules explain why much of the code looks the way it does.

1. **Important words are fixed, not generated.** The alert, the recap and the goodbyes come from templates in `scripts.py`.
2. **The model alone can't make the big decisions.** Confirming who is on the line, or that a traveller is safe, is never left to it. The contact is confirmed only if the model and a plain word check agree, and the traveller's call uses no model at all.
3. **What was *heard* matters, not what was *sent*.** If someone interrupts, the code works out which words were actually played.
4. **A failure is never silence.** If the model fails, a fixed line is spoken.
5. **Never ring twice for the same reason by accident, and never forget an alert.** The dialer saves its plan before it acts and can resume after a crash.

---

## 2. Folder layout

```text
voice-service/
├── call.py             One call: joins audio, agent and transport
├── callcontext.py      Turns journey data into audio settings input
├── server.py           The real service: listens for events and calls people
├── campaign.py         A whole campaign on real phones, without the web app
├── bot.py              Try one call in a browser (dummy data)
├── phone.py            Ring one phone by hand (dummy data)
├── requirements.txt
│
├── audio/              Everything between raw sound and text
│   ├── settings/       What can be tuned: timings, voices, word lists
│   ├── logic/          Pure decisions, no Pipecat
│   ├── pipeline/       The Pipecat parts that use that logic
│   └── example_browser.py   Try the audio layer without the real agent
│
├── agent/              The brain: what to say and when to end
│   ├── service.py      Connects the brain to Pipecat
│   ├── graph.py        Contact alert flow
│   ├── agents/         One file per stage of the contact alert
│   ├── checkin/        Check-in flow
│   ├── facts.py, scripts.py, prompts.py, tools.py
│   ├── identity.py, safety.py      Checks on people and on the model
│   ├── state.py, frames.py         Data shapes
│   ├── writeback.py    Old, unused in real calls
│   └── evals.py        Checks prompts against the real model
│
├── dialer/             Who to call, when, and what happened
├── dummy/              Made-up journeys and campaigns, and layer1.py: a stand-in for the web app
├── tests/              Tests for whole calls and the dialer
└── logs/               One file per call
```

### Which part may import which

```mermaid
flowchart TD
    ENTRY["Entry points<br/>server.py, campaign.py, bot.py, phone.py"] --> DIALER["dialer/"]
    ENTRY --> CALL["call.py"]
    DIALER --> CALL
    CALL --> CTX["callcontext.py"]
    CALL --> AGENT["agent/"]
    CALL --> AUDIO["audio/"]
    AGENT --> AUDIO
    DIALER -. "facts, scripts" .-> AGENT
    DIALER -. "time limits,<br/>voicemail check" .-> AUDIO
```

`audio/` knows nothing about the agent or the dialer. The agent uses audio, but never the dialer. Keep it that way: it is what lets you test each layer alone.

---

## 3. One call: `call.py`

This is the most important file. It joins the three layers.

**`Call`** is the shared base class.

| Method | What it does |
|---|---|
| `__init__` | Builds the facts, the audio settings, the audio layer (`self.audio`) and the agent (`self.brain`) |
| `factsFrom` | Turns journey data into facts. Each subclass has its own version |
| `build(transport)` | Puts the pipeline together and connects the events |
| `run(transport)` | Builds, then runs until the call ends |
| `journeyChanged` | Passes fresh journey data to the agent during the call |

The subclasses are small:

- **`ContactCall`** uses `buildGraph` and the purpose `contact_alert`. It also takes `escalation`: why the alert started and when the text was sent.
- **`CheckInCall`** uses `buildCheckInGraph` and the purpose `checkin`. It ignores an earlier "I'm safe", because that answered an older question, not this one.

### The pipeline

Pipecat passes small messages, called **frames**, from one step to the next. A frame can hold a piece of audio, some text, or a signal such as "the user stopped talking".

```mermaid
flowchart LR
    IN["transport.input()<br/>sound in"] --> STT["TurnSafeSTT<br/>speech to text"]
    STT --> GUARD["AudioGuard<br/>danger words, voicemail"]
    GUARD --> USER["User aggregator<br/>collects one full turn"]
    USER --> BRAIN["LangGraphLLMService<br/>the agent"]
    BRAIN --> TTS["TTS<br/>text to speech"]
    TTS --> OUT["transport.output()<br/>sound out"]
    OUT --> ASSIST["Assistant aggregator<br/>remembers played words"]
    OBS["TraceObserver<br/>watches, logs, measures"] -. "sees every frame" .- BRAIN

    classDef t fill:#dbeafe,stroke:#2563eb,color:#111
    classDef a fill:#dcfce7,stroke:#16a34a,color:#111
    classDef g fill:#fef3c7,stroke:#d97706,color:#111
    class IN,OUT t
    class STT,GUARD,TTS,OBS a
    class BRAIN g
```

Blue is transport, green is audio, yellow is the agent. White steps are standard Pipecat parts.

**Why the assistant aggregator comes last:** it sits after the output, so the conversation history holds only words that were really played. Moving it would break the "what did they hear?" logic.

### What the layers tell each other

| Direction | What | How |
|---|---|---|
| Audio → agent | A finished turn | `LLMContextFrame` through the pipeline |
| Audio → agent | Call started, person is silent | `on_call_start` and `on_silence` hooks, sent on as an `AgentEventFrame` |
| Audio → agent | Danger words, played words, why it ended | `audio.state` (`AudioState`) |
| Agent → audio | Speech | Text frames through the pipeline |
| Agent → audio | "They asked me to wait" | `audio.pause_silence(seconds)` |
| Agent → audio | Hang up | `audio.end_call(reason=...)` |

Both layers share one call id. On phone calls it is Twilio's call SID.

### `callcontext.py`

`audioContext()` turns the web app's journey data (the **call-context**) into the input for `AudioSettings.for_call()`. It adds the names and places as `keyterms`, so speech recognition is more likely to hear them correctly.

---

## 4. One turn of conversation

A **turn** is one person speaking until they finish. This is what happens when the contact asks a question:

```mermaid
sequenceDiagram
    participant P as Person
    participant S as Speech to text
    participant G as AudioGuard
    participant U as User aggregator
    participant B as LangGraphLLMService
    participant L as Graph and model
    participant V as Text to speech

    P->>S: "Where is she?"
    S->>G: partial transcript
    G->>G: danger word? voicemail?
    G->>U: transcript passes through
    U->>U: turn starts, bot stops talking
    S->>U: final transcript, user is done
    U->>B: LLMContextFrame (conversation so far)
    B->>B: turnEvent(): text, heard, history, emergency
    B->>L: run the graph once
    L-->>B: {"say": sentence}, one at a time
    B-->>V: text
    V-->>P: speech
```

Points to remember:

- **A turn starts from words, not noise.** A cough doesn't interrupt the bot.
- **AssemblyAI decides when the person has finished.** It uses the words as well as the silence.
- **The graph runs once per input.** It speaks, updates its state and stops until the next input.
- **Speech is sent sentence by sentence.** The person hears the first sentence before the model has finished.

---

## 5. Transport layer

The transport moves sound in and out. There is no `transport/` folder: Pipecat provides the transports, and this code sets them up.

```mermaid
flowchart TD
    B["bot.py<br/>dummy data"] -- "WebRTC, 16 kHz in, 24 kHz out" --> C["call.run(transport)"]
    P["phone.py<br/>dummy data, one call"] -- "Twilio websocket, 8 kHz" --> C
    S["server.py → PhoneStream<br/>real journeys, many calls"] -- "Twilio websocket, 8 kHz" --> C
```

- `PipelineBuilders.transport_params()` in `audio/pipeline/builders.py` describes the two supported transports: `webrtc` and `twilio`.
- Pipecat's `create_transport()` picks one of them, depending on how the call arrived.
- After that, `call.py` works the same way for both.

### `bot.py`: browser

| Function | What it does |
|---|---|
| `bot()` | Pipecat's runner calls this for each browser connection |
| `dummyCall()` | Builds a `ContactCall` or, for `SCENARIO=checkin`, a `CheckInCall` from a dummy journey. Results go to the web app if `INTERNAL_API_URL` is set, otherwise to the log |
| `printCheatSheet()` | Prints who you are playing and what the bot knows |

### `phone.py`: one phone, by hand

| Part | What it does |
|---|---|
| `PhoneLine` | A tiny server that accepts exactly one audio stream: ours. It checks Twilio's signature and a one-time token |
| `tunnelWorks()` | Checks that the public address leads here **before** dialling, so nobody answers a dead call |
| `callPhone()` | Dials, follows the status every second, and hangs up if you press Ctrl-C |
| `main()` | Starts the server, checks the tunnel, places the call, stops the server |

The other phone files, such as `stream.py`, `place.py` and `webhooks.py`, are explained in [section 10.8](#108-every-dialer-file-in-detail).

Add `--checkin` to ring with the check-in instead of the alert.

### `campaign.py`: the whole flow, without the web app

It runs the real `VoiceService` and gives it `dummy/layer1.py` instead of the web app.

| Part | What it does |
|---|---|
| `openRun()` in `dummy/layer1.py` | Starts a campaign from `campaigns.json`, or finds the unfinished one of the same command |
| `Layer1` in `dummy/layer1.py` | Answers the dialer's seven requests with the web app's rules, and saves every change in Redis, without phone numbers |
| `main()` | Checks the allowlist, the Redis and the tunnel. Nobody is rung until all three are right |
| `follow()` | Prints each step until everyone has a result |

Redis is in memory unless you give `--redis`. With `--redis`, the same command after a stop or crash carries on where it was. Ctrl-C hangs up.

### `dialer/line.py`: shared by `phone.py` and the server

| Function | What it does |
|---|---|
| `phoneNumber()` | Checks a number has a country code, and removes spaces |
| `publicHost()` | Checks the public `https://` address and returns its host |
| `timeLimit()` | Twilio's hard limit for a call: one minute more than our own |
| `streamUrl()`, `streamTwiml()` | Build the instructions that tell Twilio where to send the audio |
| `openStream()` | Checks the signature, accepts the websocket, returns the call SID and our parameters |

---

## 6. Audio layer (`audio/`)

It owns everything between raw sound and text: listening, turn-taking, danger words, silence, voicemail, speaking and measuring delays.

It has three parts. **`settings/`** holds values, **`logic/`** makes decisions, and **`pipeline/`** connects them to Pipecat.

### 6.1 `settings/`: what can be tuned

| File | Contents |
|---|---|
| `audio.py` | `AudioSettings`: every setting for one call. It can't change during the call |
| `presets.py` | Values per call purpose and per speaking style |
| `words.py` | Word lists: backchannels, danger phrases, interrupt words, voicemail, wrong person |

`AudioSettings.for_call()` combines the values. Later steps win:

```mermaid
flowchart LR
    A["1. Defaults in<br/>AudioSettings"] --> B["2. Call purpose<br/>PURPOSE_PRESETS"]
    B --> C["3. Speaking style<br/>SPEECH_PROFILE_PRESETS"]
    C --> D["4. Per-call values<br/>transport, names, 'audio'"]
    D --> E["Checked and frozen<br/>AudioSettings"]
```

For the `sos` purpose, the SOS preset is applied again after step 3, so speed wins. Twilio calls always use 8 kHz. A misspelled setting name raises an error.

The main presets:

| Setting | `checkin` | `contact_alert` | `sos` (unused today) |
|---|---|---|---|
| Greeting | "Hi, it's NightShift, checking in on your journey. Are you okay?" | "Hello, this is NightShift, calling with an urgent safety alert." | "This is NightShift. I'm here. Are you safe right now?" |
| Quiet before "Are you there?" | 8 s | 6 s | 5 s |
| Prompts before giving up | 2 | 1 | 1 |
| Longest call | 5 min | 5 min | 15 min |
| Danger phrases | On | **Off** | On |

Danger phrases are off for the contact alert on purpose. "Is she in danger?" is a question, not a cry for help.

### 6.2 `logic/`: pure decisions

These files don't use Pipecat, the network or a clock, so they are easy to test.

| File | What it decides |
|---|---|
| `text.py` | `normalize()` cleans text for comparing; `is_backchannel()` spots "uh-huh" |
| `emergency.py` | `find_phrase()` finds a phrase but respects "not": "I **don't** need help" doesn't count. `match_emergency()` also checks the safe word |
| `echo.py` | `looks_like_echo()`: is this the bot's own voice coming back? True if at least 80% of 3 or more words match |
| `decision.py` | `decide_utterance()`: what one transcript means (below) |
| `silence.py` | `SilenceMonitor`: ask "Are you there?" or give up (below) |
| `caller.py` | `check_caller()` spots voicemail or a wrong number from words. `classify_answered_by()` reads Twilio's human-or-machine result |
| `latency.py` | `LatencyTracker`: time from the end of a turn to the first reply sound |

**What one transcript means.** The order is the safety rule: danger comes first.

```mermaid
flowchart TD
    T["Transcript"] --> E{"Empty?"}
    E -- yes --> X["EMPTY"]
    E -- no --> D{"Danger phrase<br/>or safe word?"}
    D -- yes --> EM["EMERGENCY<br/>stop the bot, set the flag"]
    D -- no --> I{"'stop', 'wait', 'no'...?"}
    I -- yes --> F["FORCE_INTERRUPT<br/>stop the bot"]
    I -- no --> B{"Is the bot<br/>talking?"}
    B -- no --> S["START_TURN"]
    B -- yes --> EC{"The bot's<br/>own words?"}
    EC -- yes --> IE["IGNORE_ECHO"]
    EC -- no --> BC{"Only 'uh-huh',<br/>'okay'...?"}
    BC -- yes --> IB["IGNORE_BACKCHANNEL"]
    BC -- no --> S
```

**Silence.** `on_idle()` is called each time the person has been quiet for too long.

```mermaid
stateDiagram-v2
    [*] --> LISTENING
    LISTENING --> PROMPTED: quiet, ask "Are you there?"
    PROMPTED --> LISTENING: person speaks, count resets
    PROMPTED --> PROMPTED: still quiet, prompts left
    PROMPTED --> NO_RESPONSE: no prompts left, hang up
    LISTENING --> ENDED: call ends
    PROMPTED --> ENDED: call ends
    NO_RESPONSE --> ENDED
```

When it gives up, it also says why:

- **`possible_emergency`:** the person spoke earlier and then went quiet, or there was sound on the line.
- **`missed_call`:** a machine answered, or the line was dead.

### 6.3 `pipeline/`: the Pipecat parts

`AudioProcessing` in `layer.py` is the class the rest of the code uses. It is built from two helper classes, so its methods are spread over three files:

```mermaid
classDiagram
    class AudioProcessing {
        layer.py
        settings, state, hooks, silence
        attach()
    }
    class PipelineBuilders {
        builders.py
        transport_params()
        build_stt()
        build_tts()
        input_processors()
        output_processors()
    }
    class CallControl {
        control.py
        greet()
        say()
        handle_silence()
        pause_silence()
        on_amd_result()
        end_call()
        cleanup()
    }
    class AudioState {
        state.py
        bot_speaking
        emergency
        last_played_words
        end_reason
    }
    class AudioHooks {
        hooks.py
        on_call_start
        on_silence
        on_emergency
    }
    PipelineBuilders <|-- AudioProcessing
    CallControl <|-- AudioProcessing
    AudioProcessing --> AudioState
    AudioProcessing --> AudioHooks
```

**`layer.py`: `attach()`** connects Pipecat's events to our code:

| Event | What happens |
|---|---|
| Client connected | Start the time limit, speak the greeting, run `on_call_start` |
| User turn started | Cancel any "please wait" pause |
| User turn stopped | Log what they said, run `on_user_turn` |
| User idle | `handle_silence()` |
| Pipeline error | End the call if speech recognition or speech output is permanently broken |
| Client disconnected | Clean up and stop the pipeline |

**`builders.py`** creates the parts:

| Method | Creates |
|---|---|
| `transport_params()` | Settings for browser and Twilio |
| `pipeline_params()` | Sample rates, metrics on |
| `build_stt()` | AssemblyAI speech recognition, with an optional backup |
| `build_tts()` | AssemblyAI speech output |
| `build_noise_filter()` | Optional RNNoise or Krisp filter. Off by default |
| `build_turn_strategies()`, `user_aggregator_params()` | Rules for when a turn starts and stops, and the silence timer |
| `input_processors()`, `output_processors()`, `observer()` | The lists `call.py` puts in the pipeline |
| `trace_attributes()`, `worker_kwargs()` | Labels for metrics, and options for tracing |

**`control.py`** acts during the call:

| Method | What it does |
|---|---|
| `greet()`, `say()` | Speak a fixed line. `greet()` can also ask a model, but both real calls use fixed text |
| `handle_emergency()` | Set the danger flag for the rest of the call and run `on_emergency` |
| `clear_emergency()` | Remove the flag. Nothing calls it today |
| `handle_silence()` | Speak the next prompt, or end the call |
| `pause_silence()`, `resume_silence()` | Don't ask "Are you there?" while someone fetches a pen |
| `on_amd_result()` | Use Twilio's voicemail result |
| `handle_caller_check()` | On voicemail, hang up without leaving any journey details |
| `end_call()` | Finish what is queued, then hang up. Safe to call twice |
| `fail_call()` | A speech service died: apologise and hang up |
| `cleanup()` | Stop timers and run `on_call_end` |

**The other files:**

| File | What it does |
|---|---|
| `guard.py` | `AudioGuard` checks every transcript right after speech recognition. It reacts to danger words in *partial* text, before the person finishes the sentence. It also measures whether the line is live |
| `turn.py` | `TranscriptTurnStartStrategy` starts a turn from words. `decide()` calls `decide_utterance()` with this call's settings |
| `stt.py` | `TurnSafeSTT` protects final transcripts, so an interruption can't throw away the sentence that caused it |
| `observer.py` | `TraceObserver` writes the readable log, remembers the played words, and measures delays |
| `hooks.py` | `AudioHooks` lists the callbacks. `HookRunner` runs them in the background, so a slow or broken one can't harm the call |
| `state.py` | `AudioState`: live values the agent may read. Only the audio layer writes them |
| `sessionlog.py` | `session_log()` opens one log file per call |

`audio/example_browser.py` runs this layer with a simple stand-in model. Use it to test listening, interruptions and danger words by themselves.

---

## 7. Agent layer: shared parts (`agent/`)

The agent decides what to say. It uses **LangGraph**: a graph where each node is a function that handles one situation.

### 7.1 `service.py`: the bridge to Pipecat

`LangGraphLLMService` sits where a normal language model would sit in the pipeline. For each input, it runs the graph and turns the graph's output into speech or actions.

| Method | What it does |
|---|---|
| `attach()` | Listens to the audio layer's call-start and silence hooks |
| `process_frame()` | Receives a finished turn or an event and starts `respond()` |
| `turnEvent()` | Builds the input: what they said, what they had heard, recent history, danger flag |
| `conversation()` | Reads the conversation as plain messages |
| `stream()` | Runs the graph with the current facts, model and time |
| `respond()` | Acts on each piece of graph output |
| `updateJourney()` | Replaces the facts during the call. Good news interrupts the bot |
| `runEffect()`, `guarded()` | Save a result in the background, without breaking the call if it fails |
| `cleanup()` | However the call ended, report its result once |

`defaultModel()` is created only for the contact's call. It sets the model (`gpt-6-luna`) with a 2.5-second timeout and one retry. The history sent to it is the last 12 messages.

**Graph nodes never talk to Pipecat.** They only write small dictionaries:

| Output | Meaning |
|---|---|
| `{"say": text}` | Speak it |
| `{"say": text, "final": True}` | Speak it, and don't allow interruptions |
| `{"hold": seconds}` | Don't ask "Are you there?" for this long |
| `{"end": result}` | Hang up after speaking |
| `{"effect": {...}}` | Something to save |

This is why the whole conversation can be tested without any audio.

### 7.2 Facts, words and tools

| File | What it does |
|---|---|
| `facts.py` | `buildIncidentFacts()` turns the call-context into `IncidentFacts`: names, reason, missed check-ins, route, last safe time. Missing data stays `None`; nothing is guessed |
| `scripts.py` | `Scripts`: every fixed line of the contact alert. `briefingSegments()` returns the alert in order. `factsText()` is what the model may use to answer |
| `prompts.py` | Instructions for the model: a shared safety text, plus one prompt each for greeting, questions and closing |
| `tools.py` | The actions the model may choose, such as `confirm_contact` or `hold`, and helpers that clean its arguments |
| `state.py` | `CallState` is what the graph remembers. `CallContext` is given fresh to each run |
| `frames.py` | `AgentEventFrame` carries events that aren't speech. An interruption never drops it |

### 7.3 The two safety checks

**`identity.py`: who is speaking?** `whoIsSpeaking()` reads the words and returns `contact`, `someone_else`, `yes` or `None`. A bare "yes" counts only if the person had just heard "Am I speaking with Priya?" (`justAsked()`).

**`safety.py`: may the bot say this?** `SafetyFilter` checks every sentence from the model before it is spoken. It replaces a sentence that:

- says police or help is coming, or was called;
- contains a phone number;
- claims the traveller is safe, in danger, or at a place;
- gives medical advice.

It uses patterns, so it catches common wordings, not every possible one.

### 7.4 `agents/base.py`: tools for each node

`Turn` is a helper made for one node run. `Reply` holds the model's text and chosen tools.

| Method | What it does |
|---|---|
| `say()`, `effect()` | Write an output |
| `isQuestion()` | Does their sentence end in "?"? Stops "Can you call her?" being saved as "I'll call her" |
| `ask()` | The one model call of the turn. Streams checked sentences. Gives up if there is no first sentence within 4 seconds |
| `stay()` | Finish and wait for the next input |
| `handOff()` | Move to another stage now |
| `hold()` | Say "Sure, I'll wait" and pause the silence timer |
| `end()` | Say the last line and hang up |

---

## 8. The contact alert conversation

`agent/graph.py` builds this graph. `Router` runs first for every input, then sends it to one node.

```mermaid
flowchart TD
    START(["One input"]) --> R["Router<br/>what did they hear?<br/>which stage?"]
    R -- "not speech" --> EV["Events<br/>start, silence,<br/>journey change, call ended"]
    R --> G["Greeting<br/>is this the contact?"]
    R --> BR["Briefing<br/>tell the facts"]
    R --> Q["Questions<br/>answer, ask for an action"]
    R --> C["Closing<br/>recap, goodbye"]

    G -- "confirmed" --> BR
    BR -- "heard it all" --> Q
    BR -- "I'll go there now" --> C
    Q -- "I'll call her" --> C
    Q -- "repeat that" --> BR
    C -- "one more thing" --> Q
```

Every node can also stay in its stage and wait for the next input.

**`Router`** does three things:

1. Works out which parts of the briefing were really played (`heard()`), so nothing important is skipped after an interruption.
2. Counts turns. A stage that goes on too long moves forward: 6 turns for briefing, 12 for questions, 3 for closing.
3. Picks the node. It never speaks and never uses the model.

**`Events`** handles everything that isn't speech, using fixed lines only:

| Event | What happens |
|---|---|
| `call_started` | Asks "Am I speaking with ...?" |
| `silence` | During questions, asks what they will do. During closing, says goodbye |
| `journey_update` | If the journey is over, says so and ends. If the location changed, gives the new one |
| `capped` | Closing took too long: says goodbye |
| `call_ended` | Works out the final result and saves it as `contact_called` |

### The four stages (`agent/agents/`)

**`greeting.py`** finds out who answered. Its prompt contains no alert details, so it can't leak any. The stage passes only if the model *and* `whoIsSpeaking()` agree. If someone else answers, it asks for the contact.

**`briefing.py`** speaks the alert from the template: what happened, the journey, the last safe time, the location, what has been done. If they interrupt:

| They say | The bot does |
|---|---|
| "Repeat that" | Repeats what they missed, or all of it if they had heard it |
| "Wait" | Waits |
| "Go on" | Continues from where it stopped |
| "Oh my god" | Says a calming line, then the location |
| A question | Answers in one sentence, then continues |

**`qa.py`** answers from the facts only, then asks one clear question: can you call, or go there? `toolsFor()` hides some tools when they asked a question, so a question can't be saved as a promise. `act()` carries out the tool the model chose.

**`closing.py`** gives a one-line recap, asks if there is anything else, and says goodbye. They can go back to questions twice. "I can't do it after all" cancels an earlier promise.

### Results of a contact call

| Result | Meaning | Ring again? |
|---|---|---|
| `committed` | They will go there, call the traveller, or call the police | No |
| `acknowledged_no_action` | They heard the alert but didn't promise anything | No |
| `hung_up_after_briefing` | They heard the main facts, then hung up | No |
| `declined`, `wrong_person` | They refused, or it's the wrong number | No |
| `cancelled_safe` | The journey was settled during the call | No |
| `not_available` | Someone else answered and couldn't fetch them | **Yes** |
| `hung_up_before_briefing` | They hung up too early | **Yes** |
| `voicemail`, `no_answer`, `failed` | Nobody heard the alert | **Yes** |

"Ring again" is decided by `NOT_REACHED` in `dialer/escalate.py`.

---

## 9. The check-in conversation

`agent/checkin/` is smaller, because it has one job: find out if the traveller is okay.

| File | What it does |
|---|---|
| `graph.py` | `ask()` handles speech, `events()` handles everything else, `route()` picks one, `resultOf()` works out the result |
| `answers.py` | `wordsSay()` judges the words as `safe`, `help`, `worry` or unclear. `questionHeard()` says which question they are answering: the last thing they heard. `someoneElse()` spots another speaker |
| `scripts.py` | `CheckInScripts`: every line the bot can say |

**It uses no language model.** The greeting already asks "Are you okay?", so the graph starts with the answer.

```mermaid
flowchart TD
    A["Traveller answers"] --> C{"What do the words say?"}
    C -- "clear no, or 'help me'" --> HELP(["help_requested"])
    C -- "danger words, or a doubtful no" --> Q["Ask 'Do you need help?'"]
    C -- "clearly safe" --> SAFE(["confirmed_safe"])
    C -- "anything else" --> T{"4th unclear<br/>answer?"}
    T -- yes --> U(["uncertain"])
    T -- no --> AG["Ask again, wait, say who is calling,<br/>or ask for the traveller"]
    AG --> A
    Q --> K{"Clearly safe?"}
    K -- yes --> SAFE
    K -- "anything else" --> HELP
```

This picture is simplified; `ask()` has the exact order. The important behaviour:

- **"Yes" depends on the question.** After "Are you okay?" it means safe. After "Do you need help?" it means help.
- **Every word must be harmless.** `PHRASES` in `answers.py` lists what is. One unknown word, as in "Yeah, I guess" or "Yes, my driver is acting weird", makes the bot ask again.
- **Danger is remembered.** After danger words, only a clear "no" to "Do you need help?" counts as safe.
- **Hanging up after danger words counts as `help_requested`.**
- **Someone else saying "she's fine" doesn't count.** The bot asks for the traveller.

---

## 10. Dialer (`dialer/` and `server.py`)

Sections 10.1 to 10.7 explain the flow. [Section 10.8](#108-every-dialer-file-in-detail) explains every file.

The dialer decides whom to call and makes sure the result is recorded, even after a crash.

### 10.1 `server.py`

`VoiceService` creates all the parts and starts four loops:

| Loop | How often | What it does |
|---|---|---|
| SOS events | Constantly | Reads `voice:sos` |
| Check-in events | Constantly | Reads `voice:checkins` |
| `checkIns.sweep` | Every 30 s | Asks the web app for due check-ins, in case an event was lost |
| `catchUp` | Every 15 s | Finishes calls and alerts left open by a crash or a lost message |

The loops start and stop in `lifespan()`. SOS has its own loop, so it never waits behind a queue of check-ins.

`allowedNumbers()` is a safety lock. Unless `APP_ENV` is `production`, only numbers in `DIAL_ALLOWLIST` can be called or texted. An empty list means nobody.

### 10.2 The files at a glance

Each file is explained in detail in [section 10.8](#108-every-dialer-file-in-detail).

| File | Main parts | What it does |
|---|---|---|
| `consumer.py` | `Consumer`, `Triggers`, `catchUp`, `forever` | Reads events and starts the right action. An event is confirmed only after its work is done |
| `checkins.py` | `CheckIns` | Handles a check-in from "due" to its saved outcome |
| `escalate.py` | `Escalation`, `smsText` | Texts and calls the contact |
| `place.py` | `Dialer` | Everything asked of Twilio: call, find a lost call, hang up, text |
| `stream.py` | `PhoneStream` | Connects a call's audio to the right conversation |
| `webhooks.py` | `webhooks` | Receives call status and voicemail results from Twilio |
| `finish.py` | `Finaliser` | Records one result per call |
| `results.py` | `checkInOutcome`, `contactResult` | Turns what Twilio and the agent saw into one result |
| `store.py` | `DialStore` | Saves progress in Redis |
| `api.py` | `NightShiftApi` | Talks to the web app, with retries |
| `line.py` | | Shared Twilio basics ([section 5](#5-transport-layer)) |

### 10.3 A check-in from start to finish

```mermaid
sequenceDiagram
    participant W as Web app
    participant R as Redis
    participant C as CheckIns
    participant D as Dialer
    participant T as Twilio
    participant S as PhoneStream
    participant F as Finaliser

    W->>R: checkin.due
    R->>C: Consumer, then Triggers
    C->>W: claim (only one worker wins)
    C->>W: read fresh call-context
    C->>D: place(dialId, phone)
    D->>R: save the intent and a one-time token
    D->>T: create the call
    C->>W: started
    T->>S: person answered, audio stream opens
    S->>R: use up the token
    S->>W: read fresh call-context
    S->>S: run CheckInCall
    S->>R: save the agent's result
    T->>F: status: completed (webhook)
    F->>W: outcome
    Note over F,W: Help, or last attempt missed?<br/>Alert the contact too
```

The **claim** stops two workers calling the same person. The **intent** is saved before dialling. If the server crashes in between, `recover()` asks Twilio whether the call exists instead of ringing again.

### 10.4 The life of one call

```mermaid
stateDiagram-v2
    [*] --> intent: saved before dialling
    intent --> dialled: Twilio accepted it
    dialled --> ringing
    ringing --> answered
    answered --> streaming: audio connected
    streaming --> ended
    intent --> ended: refused
    dialled --> ended: busy, failed
    ringing --> ended: no answer
    answered --> ended
    ended --> written: result saved
    written --> [*]
```

`DialStore.advance()` only moves forward, so late or repeated messages from Twilio change nothing.

`Finaliser.finish()` is called from three places: Twilio's status webhook, the end of the conversation, and the catch-up loop. Whichever comes when everything is known writes the result. It waits up to 20 seconds for the agent's own result.

### 10.5 Alerting the contact

```mermaid
flowchart TD
    A["SOS event"] --> D
    B["Traveller asked for help"] --> D
    C["Last check-in attempt missed"] --> D
    D["decide()<br/>save that an alert is owed"] --> P{"Journey still open and<br/>contact's consent OK?"}
    P -- no --> X["Log escalation_skipped, stop"]
    P -- yes --> E["Mark the journey escalated"]
    E --> N["notify()<br/>send one text"]
    N --> K["Place the contact call"]
    K --> H{"Did they hear<br/>the alert?"}
    H -- yes --> Z["Done"]
    H -- no --> L{"3 calls made?"}
    L -- "no, wait 2 min" --> K
    L -- yes --> G["Log contact_not_reached, stop"]
```

- Each step is saved, so `resume()` can continue after a crash without sending a second text.
- `decide()` runs *before* a missed outcome is recorded. A crash can then cause a repeat check, but never a forgotten alert.
- A failed text doesn't stop the call.
- An SOS pressed after an earlier alert finished starts a new alert. One pressed during an alert doesn't.
- Alerts ignore the limit on simultaneous calls. Check-ins wait for a free line.

### 10.6 What is stored in Redis

| Key | Contents |
|---|---|
| `voice:sos`, `voice:checkins` | Events from the web app |
| `dial:{dialId}` | One call: state, purpose, journey, results |
| `call:{callSid}` | Which dial a Twilio call belongs to |
| `dials:open`, `escs:open` | Calls and alerts not finished yet, with the next time to look |
| `calls:live` | People on a call now, so nobody gets two calls at once |
| `esc:{journeyId}:{reason}` | One alert and its progress |
| `seen:{eventId}` | Events already handled |
| `lock:{name}` | Only one worker at a time |

No phone numbers or transcripts are stored there.

### 10.7 Web app endpoints used

All are under `/internal/v1`. Details are in [`INTERNAL_API.md`](INTERNAL_API.md).

| Method in `api.py` | Endpoint | Purpose |
|---|---|---|
| `due()` | `GET /checkins/due` | Find due check-ins |
| `callContext()` | `GET /journeys/{id}/call-context` | Read everything about a journey |
| `claim()` | `POST /checkins/{id}/claim` | Reserve a check-in |
| `started()` | `POST /checkins/{id}/started` | The phone is ringing |
| `outcome()` | `POST /checkins/{id}/outcome` | Save the result |
| `escalate()` | `POST /journeys/{id}/escalate` | Mark the journey as escalated |
| `event()` | `POST /journeys/{id}/events` | Add a line to the journey log |

Two errors matter: `Refused` means trying again won't help, and `Gone` means the journey or check-in no longer exists. Other failures are tried up to four times.

### 10.8 Every dialer file in detail

The 11 files fall into five groups. Each file below lists what it does, its functions, who uses it, and what to know before changing it.

```mermaid
flowchart TD
    subgraph g1["1. What starts a call"]
        consumer["consumer.py"]
    end
    subgraph g2["2. The rules"]
        checkins["checkins.py"]
        escalate["escalate.py"]
    end
    subgraph g3["3. Twilio and the phone line"]
        place["place.py"]
        line["line.py"]
        stream["stream.py"]
        webhooks["webhooks.py"]
    end
    subgraph g4["4. How a call ends"]
        finish["finish.py"]
        results["results.py"]
    end
    subgraph g5["5. Memory and the web app"]
        store["store.py"]
        api["api.py"]
    end

    consumer --> checkins
    consumer --> escalate
    checkins --> place
    escalate --> place
    checkins -- "alert the contact" --> escalate
    place --> line
    stream --> line
    webhooks -- "call ended" --> finish
    stream -- "conversation ended" --> finish
    finish --> results
    finish --> checkins
    finish --> escalate
```

To keep the picture readable, `store.py` and `api.py` have no arrows: most of the other files use them.

| If you ask... | Look in |
|---|---|
| Why did this call start? | `consumer.py`, `checkins.py`, `escalate.py` |
| Why did it not ring? | `place.py`, then `store.py` |
| Why was there no sound? | `line.py`, `stream.py` |
| Why was this result saved? | `results.py`, `finish.py` |
| Why was the contact called, or not? | `escalate.py` |

---

#### `consumer.py`: what starts a call

It listens for events from the web app and passes each one to the right place.

**`Consumer`** reads one Redis stream. There are two: one for SOS and one for everything else.

| Method | What it does |
|---|---|
| `prepare()` | Creates the reader group in Redis at startup. Does nothing if it exists |
| `once()` | First picks up events that a worker read but didn't finish within 60 seconds. Then waits up to 2 seconds for new ones |
| `process()` | Handles each event, marks it as seen, then confirms it to Redis |

**The order in `process()` matters.** An event is marked as seen only *after* its work succeeded. If the service crashes in between, the event comes back. If the work fails, it isn't confirmed, so it is tried again about a minute later. An event about a journey that no longer exists is dropped.

**`Triggers.handle()`** decides what each event leads to:

| Event | Action |
|---|---|
| `checkin.due` | `checkIns.call()` |
| `sos.requested` | `escalation.sos()` |
| `journey.updated`, `journey.cancelled`, `checkins.rescheduled` | Gives fresh journey data to any live call about that journey |

**Two helper functions:**

- `catchUp()` goes through the open calls or alerts that are due for another look. If one fails, the others still run.
- `forever()` repeats a step for as long as the service runs. An error is logged and doesn't stop the loop.

**Used by:** `server.py`, which starts the loops.

---

#### `checkins.py`: the rules for calling the traveller

`CheckIns` handles one check-in, from "it is due" to "the result is saved".

| Method | What it does |
|---|---|
| `call()` | Claims the check-in, reads fresh journey data, and places the call |
| `sweep()` | Asks the web app for due check-ins and calls each one. Catches events that were lost |
| `markStarted()` | Tells the web app that the call was placed. If the call is no longer wanted and nobody is talking yet, it hangs up |
| `reclaim()` | Takes the check-in back if our reservation ran out during the call |
| `report()` | Saves the result, and alerts the contact if needed |

`statusOf()` is a small helper that finds one check-in's status in the journey data.

**What `call()` checks before ringing:**

1. Did we win the claim? If another worker has it, stop.
2. Is the journey still active, and the check-in still ours? If not, stop.
3. Is there a phone number? If not, the result is `unreachable`.
4. Is a line free? If not, nothing is placed. The claim runs out after 60 seconds and the check-in is picked up again later.

**What `report()` decides:**

```mermaid
flowchart TD
    R["Result of the call"] --> H{"help_requested?"}
    H -- yes --> A["Contact must be alerted"]
    H -- no --> M{"Missed, and no<br/>attempts left?"}
    M -- yes --> A
    M -- no --> L{"Next call would start<br/>after the time limit?"}
    L -- yes --> A
    L -- no --> O["Save the result"]
    A --> D["escalation.decide()"]
    D --> O2["Save the result"]
    O2 --> N["escalation.notify()<br/>text and call"]
```

The alert is decided *before* the result is saved. If the service crashes between the two, the alert is still remembered.

**Good to know:** this file doesn't wait between attempts. The web app does: a missed check-in becomes due again after `retry_gap_min`. `lastTry()` decides if this was the last call: none are left, or the next would start after `time_limit_min`, counted from when the check-in was due. The real web app doesn't send a limit yet.

**Used by:** `consumer.py`, `finish.py`, `server.py`.

---

#### `escalate.py`: the rules for alerting the contact

`Escalation` makes sure the contact is told, whatever crashes in between. Each alert is one record in Redis, named after the journey and the reason: `sos`, `help_requested` or `missed_checkins`.

| Method | What it does |
|---|---|
| `sos()` | Starts an alert for an SOS. If an earlier SOS alert is finished, it starts a new one |
| `decide()` | Saves that an alert is owed, then marks the journey as escalated |
| `pointless()` | Stops the alert if the journey is over or the contact hasn't given consent, and logs why |
| `notify()` | Sends the text, places the call, and writes to the journey log |
| `contactCalled()` | After a call: finished, or ring again? |
| `close()` | Marks the alert as done |
| `resume()` | Continues an alert that was left open |

`smsText()` writes the text message. It uses the same facts and sentences as the call, so the two can't disagree.

**Numbers you can change at the top of the file:**

| Name | Value | Meaning |
|---|---|---|
| `CALLS` | 3 | Calls to the contact before giving up |
| `CALL_GAP_S` | 120 | Seconds between those calls |
| `NOT_REACHED` | List of results | Results that mean "ring again" |

**Good to know:** the text is sent once per alert, because its id is saved. A lost reply from Twilio can still cause a second text. The code prefers two texts to none.

**Used by:** `consumer.py`, `checkins.py`, `finish.py`, `server.py`.

---

#### `place.py`: everything we ask Twilio to do

`Dialer` is the only class in the service that rings phones or sends texts. (`phone.py` has its own small version for manual tests.)

| Method | What it does |
|---|---|
| `mayReach()` | Is this number allowed? Uses `DIAL_ALLOWLIST` |
| `place()` | Rings a number **once**, however often it is called with the same dial id |
| `create()` | Sends the actual request to Twilio, with all its options |
| `refuse()` | Records a call that was never placed, so its result is still reported |
| `recover()` | Finds the call SID of a call we already asked for |
| `look()` | Asks Twilio for a call's current status |
| `hangUp()` | Ends a call |
| `text()` | Sends a text message. Returns nothing if it can't be sent |

`isRefusal()` separates "Twilio said no" from "we don't know". This matters: after a "no", nothing rang. After a lost reply, the phone may be ringing right now.

**How `place()` avoids ringing twice:**

```mermaid
flowchart TD
    P["place(dialId, number)"] --> I["Save the plan in Redis"]
    I --> S{"Answer from Redis"}
    S -- "busy: on another call,<br/>or no free line" --> NO(["Don't ring"])
    S -- "known: asked before" --> REC["recover(): look it up,<br/>never ring again"]
    S -- "new" --> AL{"Number allowed?"}
    AL -- no --> RF["refuse()"]
    AL -- yes --> CR["create(): ask Twilio"]
    CR -- "accepted" --> OK(["Save the call SID"])
    CR -- "Twilio says no" --> RF
    CR -- "no reply" --> UN(["Unknown: the catch-up<br/>loop checks later"])
```

**What `create()` asks for:** ring for 30 seconds, connect the sound to our websocket, end the call at a hard time limit, tell us about each status change, and check in the background whether a machine answered.

If Twilio says "too many requests", it waits 1, 2, then 4 seconds and tries again.

**Good to know:** Twilio's library blocks while it waits, so every use runs in a separate thread. Without that, live calls would freeze.

**Used by:** `checkins.py`, `escalate.py`, `finish.py`, `server.py`.

---

#### `line.py`: shared phone line basics

Small helpers for Twilio's format, used by both `phone.py` and the real service. The function table is in [section 5](#dialerlinepy-shared-by-phonepy-and-the-server). In short, it:

- checks phone numbers and the public address;
- writes the **TwiML**: the instructions that tell Twilio to connect the sound to us;
- checks that an incoming audio connection really comes from Twilio (`openStream()`).

**Constants:**

| Name | Value | Meaning |
|---|---|---|
| `STREAM_PATH` | `/ws/twilio` | Where Twilio connects the sound |
| `RING_S` | 30 | Seconds a phone rings |
| `ENDED` | Five statuses | Twilio statuses that mean the call is over |

**Used by:** `place.py`, `stream.py`, `finish.py`, `phone.py`, `server.py`.

---

#### `stream.py`: joins the phone line to the conversation

**This is where the transport meets the audio and agent layers.** When someone picks up, Twilio opens a websocket, and `PhoneStream` runs the right conversation on it.

**`open()`** runs once per answered call:

1. Checks Twilio's signature. A stranger is refused.
2. Uses up the one-time token. A wrong or used token is refused.
3. Marks the call as `streaming`.
4. Opens a log file, builds the conversation with `join()`, and runs it until the call ends.
5. Tells `finish.py` that the conversation is over, even if it crashed.

**`join()`** builds the conversation. It reads the saved record and fresh journey data, then creates a `CheckInCall` or a `ContactCall`. It also defines two small functions:

| Function | What it does |
|---|---|
| `write()` | Saves the agent's result in Redis first, then writes to the journey log. A check-in result isn't logged here, because `finish.py` sends it as the outcome |
| `onCallStart()` | Adds the call to the `live` list. Passes on a voicemail result that arrived early. Tells the agent if the journey was settled while the phone rang |

**Good to know:** `live` is kept in this process only. With several copies of the service, an event may reach a copy that doesn't hold the call.

**Used by:** `server.py`, at the address `/ws/twilio`.

---

#### `webhooks.py`: what Twilio tells us during a call

Twilio sends us short web requests while a call runs. `webhooks()` creates two addresses for them. Both refuse requests without a valid Twilio signature, which the inner function `twilioForm()` checks.

| Address | Twilio tells us | We do |
|---|---|---|
| `/twilio/status/{dialId}` | Queued, ringing, answered, ended | Move the saved record forward. If the call ended, run `finish()` |
| `/twilio/amd/{dialId}` | A human or a machine answered | Save it. If the conversation is running, tell it at once |

`STATE_FOR` translates Twilio's status names into ours. Any status not in it counts as ended.

**Good to know:** these messages can arrive late, twice, or in the wrong order. That is safe, because a record only moves forward.

**Used by:** `server.py`.

---

#### `finish.py`: records how each call ended

`Finaliser` is the one place that reports a call's result, so it is never reported in two different ways.

| Method | What it does |
|---|---|
| `finish()` | Works out the result and reports it. Safe to call many times |
| `contact()` | Reports a contact call: writes to the journey log, then asks `escalate.py` what comes next |
| `reconcile()` | Repairs a call whose worker crashed or whose status message was lost |

**`finish()` does nothing yet if:**

- another worker is already finishing this call;
- Twilio hasn't said that the call ended;
- the agent is still writing its result. It gets up to 20 seconds (`AGENT_WAIT_S`).

In these cases a later caller, or the catch-up loop, finishes the job.

**`reconcile()`** asks what really happened:

| It finds | It does |
|---|---|
| The call ended, but wasn't reported | Runs `finish()` |
| The result was reported, but the record is still open | Closes the record |
| No call SID, and Twilio has no such call | Forgets the record, so the call can be placed again |
| Twilio says the call is over | Marks it as ended and runs `finish()` |
| The call is still running | Leaves it alone |

**Used by:** `webhooks.py`, `stream.py`, `server.py`.

---

#### `results.py`: turns the facts into one result

The smallest file. It has no network and no storage: a saved record goes in, one word comes out.

| Function | What it does |
|---|---|
| `unanswered()` | Did Twilio report `no-answer` or `busy`? |
| `machine()` | Did a machine answer? |
| `checkInOutcome()` | The result of a traveller call |
| `contactResult()` | The result of a contact call |

The first matching row wins:

| What we know | Traveller call | Contact call |
|---|---|---|
| The agent reached a result | That result | That result |
| A machine answered | `no_answer` | `voicemail` |
| Nobody answered, or busy | `no_answer` | `no_answer` |
| Failed, and the number doesn't exist (SIP 404) | `unreachable` | `failed` |
| Talked, but the agent gave no result | `uncertain` | `failed` |
| Anything else | `failed` | `failed` |

**Used by:** `finish.py`.

---

#### `store.py`: the dialer's memory

`DialStore` saves every planned call in Redis, so a crash or restart loses nothing. It never stores phone numbers or transcripts.

| Method | What it does |
|---|---|
| `intend()` | Saves the plan **before** ringing. Answers `new`, `known` or `busy` |
| `advance()` | Moves a call to a later state, never back |
| `note()` | Adds a detail, such as the agent's result |
| `takeToken()` | Checks the one-time token and uses it up |
| `get()` | Reads a call's record |
| `dialOf()` | Finds which record a Twilio call SID belongs to |
| `close()` | Marks the result as written, and frees the person and the line |
| `checkAgain()` | Sets when to look at an open record again |
| `due()` | Lists the open records to look at now |
| `drop()` | Stops looking at a record |
| `only()` | A lock: one worker at a time |

**Three small Redis scripts** (`INTEND`, `ADVANCE`, `TAKE_TOKEN`) each check something and write it in one step. As two separate steps, two workers could both pass the check and both ring the phone.

**Two small helpers:** `hashed()` scrambles the one-time token, so the real one is never stored. `flat()` puts fields in the shape Redis scripts expect.

**Constants:**

| Name | Value | Meaning |
|---|---|---|
| `STATES` | Seven states | The life of a call ([section 10.4](#104-the-life-of-one-call)) |
| `KEEP_S` | 24 hours | How long finished records are kept |
| `RECHECK_S` | 30 s | When to look at an open record again |
| `LONGEST_CALL_S` | 18 minutes | After this, a person no longer counts as "on a call" |

**What the ids look like:**

- Traveller call: `ci:{checkInId}:{attempt}`
- Contact call: `ca:{journeyId}:{contactId}:{reason}:{number}`

The same attempt always gets the same id. That is how the code recognises a call it already placed.

**Used by:** nearly every file in the folder.

---

#### `api.py`: talks to the web app

`NightShiftApi` sends every request to the web app's internal API. The methods and addresses are listed in [section 10.7](#107-web-app-endpoints-used).

All of them go through **`send()`**, which handles problems the same way:

| What happens | What `send()` does |
|---|---|
| No connection, server error, or too many requests | Tries again, up to 4 times in total, waiting longer each time |
| 404 | Raises `Gone`: it no longer exists |
| 409 or 422 | Raises `Refused`: trying again won't help |
| Success | Returns the data |

**Repeating is safe.** Most writing requests carry an `Idempotency-Key`. If the web app sees the same key twice, it does the work once. `escalate()` has no key, because repeating it is already harmless.

**Good to know:** this is the only door to layer 1. A dummy layer 1 only has to answer these seven requests, and the rest of the dialer stays the same.

**Used by:** `checkins.py`, `escalate.py`, `finish.py`, `consumer.py`, `stream.py`, `bot.py`, `server.py`.

---

## 11. Running it and settings

Run these from `voice-service/`. Each starts with `uv run --no-project --python 3.12 --with-requirements requirements.txt`.

| To do this | End the command with | Needs |
|---|---|---|
| Try the contact alert in a browser | `python bot.py`, then open `http://localhost:7860/client` | OpenAI and AssemblyAI keys |
| Ring one phone | `python phone.py +91... --url https://...` | Also Twilio and ngrok |
| Try the check-in in a browser | Put `SCENARIO=checkin` before `python bot.py` | AssemblyAI key |
| Run a whole campaign | `python campaign.py missedThenAlert --traveller +91... --contact +91...` | Twilio, ngrok, both numbers in `DIAL_ALLOWLIST` |
| Run the real service | `python server.py` | Also Redis and the web app |
| Try only the audio layer | `python audio/example_browser.py` | OpenAI and AssemblyAI keys |
| Run the tests | `python -m pytest -q` | No keys |

Setup steps for a real call are in [`Dialer-Integration.md`](Dialer-Integration.md).

Settings are environment variables, or lines in the `.env` file at the repo root.

| Variable | Used for |
|---|---|
| `OPENAI_API_KEY` | The language model |
| `ASSEMBLYAI_API_KEY` | Speech recognition and speech output |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` | Calls and texts |
| `VOICE_PUBLIC_URL` | The public address Twilio connects to |
| `INTERNAL_API_URL`, `INTERNAL_API_TOKEN` | The web app |
| `REDIS_URL` | Events and dial records. Must be the same Redis as the web app |
| `DIAL_ALLOWLIST` | Numbers that may be called outside production |
| `APP_ENV` | `production` removes the need for the list |
| `MAX_CONCURRENT_CALLS` | Limit for check-in calls. Default 10 |
| `PORT`, `LOG_LEVEL` | Default 7860 and `INFO` |

### Dummy data

`dummy/scenarios.json` has four made-up journeys: `checkin`, `hesitant`, `sos` and `contactAlert`. `asIfNow()` moves all their times so the story happened a minute ago. `bot.py` and `phone.py` use `contactAlert` unless you ask for the check-in. `campaigns.json` holds the rules for `campaign.py`; `callAttempts` is the total number of calls.

---

## 12. Tests, evals and logs

There are 471 tests. They need no keys and use fakes for the outside services.

| Folder | Tests | Covers |
|---|---|---|
| `audio/tests/` | 73 | Settings, word decisions, silence, danger words |
| `agent/tests/` | 297 | Facts, scripts, safety filter, both conversations, the Pipecat bridge |
| `tests/` | 101 | Joined calls, `phone.py`, the dialer, and whole campaigns, including crashes and repeats |

`tests/fakes.py` holds the fake Twilio and web app.

**Evals** check the prompts against the real model: `python -m agent.evals`. Add stage names to run only those, such as `greeting closing`. The check-in needs none: its examples are ordinary tests. Run it after any change to a prompt, a tool or the model. It costs a little money.

**Logs** go to `voice-service/logs/`, one file per call. They contain what people said, so treat them as private. Useful labels to search for:

| Label | Shows |
|---|---|
| `[STT]` | What speech recognition heard |
| `[DECIDE]` | Why a transcript was ignored or started a turn |
| `[TURN]` | Turns starting and ending |
| `[INTERRUPT]` | The bot being cut off |
| `[BOT]` | Which words were really played |
| `[SILENCE]`, `[EMERGENCY]`, `[CALLER]`, `[AMD]` | Silence, danger words, voicemail |
| `[AGENT]` | Model failures and saved results |
| `[METRIC]` | Delays for each turn |
| `[CALL]` | Why the call ended |

---

## 13. Where to make a change

| To change | Edit | Also check |
|---|---|---|
| Words of the contact alert | `agent/scripts.py` | `agent/identity.py` looks for "Am I speaking with"; `Router.heard()` compares spoken text |
| Words of the check-in | `agent/checkin/scripts.py` | "Are you okay?" and "Do you need help?" live in `answers.py` |
| A greeting | `audio/settings/presets.py` | The check-in greeting must contain "Are you okay?" exactly |
| How the model behaves | `agent/prompts.py` | Run the evals |
| The model | `MODEL` in `agent/service.py` | Run the evals and look at `[METRIC]` |
| Something the bot must never say | `agent/safety.py` | `agent/tests/test_safety.py` |
| A new action for the model | `agent/tools.py`, then that stage in `agent/agents/` | `agent/tests/test_graph.py` |
| A new stage | `agent/graph.py` and a new file in `agent/agents/` | `Phase` in `state.py`, `TURN_CAPS` |
| A new fact about the journey | `call_context()` in the web app, then `agent/facts.py` and `scripts.py` | `dummy/scenarios.json` |
| Danger or voicemail words | `audio/settings/words.py` | `audio/tests/test_classifiers.py` |
| Silence timing, call length | `audio/settings/presets.py` | Twilio's limit follows by itself |
| Voice or speech provider | `build_stt()`, `build_tts()` in `builders.py` | Turn-taking relies on AssemblyAI's end-of-turn signal |
| A new transport | `transport_params()` in `builders.py` | `TransportKind` and the sample rates in `settings/audio.py` |
| How often the contact is called | `CALLS`, `CALL_GAP_S`, `NOT_REACHED` in `dialer/escalate.py` | `tests/test_dialer.py` |
| How often a check-in is retried | The web app: the journey's `retry_attempts` and `retry_gap_min` | |
| A new event from the web app | `Triggers.handle()` in `dialer/consumer.py` | `INTERNAL_API.md` |
| A new kind of call | A subclass of `Call`, a preset, a graph, and `PhoneStream.join()` | `results.py`, `finish.py` |

---

## 14. Gaps and surprises found in the code

These came from reading the code for this guide. The ones that were fixed since have been removed or updated.

**Behaviour to decide on**

1. **There is only one contact.** If they decline, or never answer in three calls, the alert stops. The bot no longer promises to call someone else.
2. **A silent traveller is not treated as urgent.** The audio layer can recognise `possible_emergency`, but the check-in result is still `uncertain`. The contact is alerted only after the last retry.
3. **Safe words and speaking style don't reach real calls.** The settings exist, but the call-context doesn't send them and `call.py` doesn't pass them.
4. **The `sos` preset is unused.** An SOS alerts the contact. It never calls the traveller.
5. **The bot has no location.** The code can speak one, but the call-context doesn't send it.

**Technical gaps**

6. **WebSocket in the browser test page fails.** `transport_params()` has only `webrtc` and `twilio`. A session on 25 Dec crashed this way.
7. **Voice calls aren't traced in Langfuse.** `worker_kwargs()` prepares it, but `call.py` doesn't use it.
8. **There is no backup for speech.** AssemblyAI does both directions. A backup for recognition is supported in `build_stt()`, but not set up.
9. **A call can't survive a restart.** Its memory is in the process (`InMemorySaver`). The dialer recovers the result, not the conversation.
10. **A second server copy needs work.** Live calls are kept in one process, so journey changes and voicemail results may reach the wrong copy.
11. **Not deployed.** `render.yaml` has no voice service.
12. **No real phone call is on record.** Whole campaigns have run with real speech over a pretend Twilio connection, at 8 kHz. Real Twilio is untested.

**Leftovers**

13. `agent/writeback.py` (`EventWriter`) is used only by its test. `NightShiftApi.event()` replaced it.
14. The hooks `on_user_turn`, `on_interrupt`, `on_emergency`, `on_voicemail`, `on_turn_metrics`, `on_error` and `on_call_end` have no listener in real calls. The agent reads the danger flag from `audio.state` instead.

---

## 15. Glossary

| Term | Meaning |
|---|---|
| **AMD** | Answering machine detection: Twilio's guess whether a human or a machine answered |
| **Backchannel** | A listening noise, such as "uh-huh" |
| **Call-context** | The journey data the web app sends for a call |
| **Call SID** | Twilio's id for one call |
| **Claim, lease** | Reserving a check-in for one worker, for a limited time |
| **Dial** | One planned call and its saved record |
| **Effect** | A result the agent wants saved |
| **Escalation** | Alerting the trusted contact |
| **Frame** | One small message in a Pipecat pipeline |
| **Hook** | A function another layer registers, to be called when something happens |
| **Idempotent** | Safe to repeat: doing it twice has the same result as once |
| **Pipecat** | The library that runs the live audio pipeline |
| **LangGraph** | The library that runs the conversation as a graph |
| **STT, TTS** | Speech to text, text to speech |
| **TwiML** | The instructions Twilio follows during a call |
| **Turn** | One person speaking until they finish |
| **Webhook** | A web address that another service calls to report something |

## Related documents

The design documents explain *why* things were built this way. Parts of them describe earlier plans, so trust the code when they differ.

- [`Agent-Processing-Layer.md`](Agent-Processing-Layer.md)
- [`Audio-Processing-Layer.md`](Audio-Processing-Layer.md)
- [`Outbound-Dialer.md`](Outbound-Dialer.md)
- [`Dialer-Integration.md`](Dialer-Integration.md)
- [`INTERNAL_API.md`](INTERNAL_API.md)
