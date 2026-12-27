# NightShift voice service: how the files connect

Four diagrams, from the big picture down to the details. They match the code at commit `7ba95d9`. For explanations, see [`Voice-Service-Code-Guide.md`](Voice-Service-Code-Guide.md).

**How to read the arrows**

- A solid arrow means "calls" or "sends to".
- A dotted arrow means "reads from", "borrows a helper from", or a manual test path.
- Colours: grey is outside the part being shown, purple is the web app, blue is transport, green is audio, yellow is the agent.

---

## 1. The whole system: folders and major services

```mermaid
flowchart TB
    subgraph ext["Outside services"]
        TW["Twilio<br/>phone calls and texts"]
        AAI["AssemblyAI<br/>speech to text, text to speech"]
        OAI["OpenAI<br/>language model"]
    end

    subgraph web["web-service/ (layer 1)"]
        WORKER["app/worker.py<br/>finds due check-ins"]
        DOMAIN["app/domain/<br/>journey rules"]
        PG[("Postgres<br/>journeys, events, outbox")]
        RELAY["app/relay.py<br/>copies events to Redis"]
        INTERNAL["app/api/internal.py<br/>/internal/v1"]
        WORKER --> DOMAIN
        INTERNAL --> DOMAIN
        DOMAIN --> PG
        PG --> RELAY
    end

    REDIS[("Redis<br/>event streams,<br/>dial records")]

    subgraph voice["voice-service/"]
        subgraph entry["Ways to start"]
            SERVER["server.py<br/>the real service"]
            PHONE["phone.py<br/>ring one phone by hand"]
            BOT["bot.py<br/>test in a browser"]
        end
        DUMMY["dummy/<br/>made-up journeys"]
        DIALER["dialer/ (layer 4)<br/>who to call, when,<br/>what happened"]
        CALL["call.py<br/>joins the layers<br/>for one call"]
        CTX["callcontext.py<br/>journey to audio settings"]
        AUDIO["audio/ (layer 2)<br/>hears and speaks"]
        AGENT["agent/ (layer 3)<br/>decides what to say"]
        LOGS["logs/<br/>one file per call"]
    end

    RELAY -- "check-in due, SOS,<br/>journey changed" --> REDIS
    REDIS <--> DIALER
    DIALER -- "read journey, claim,<br/>save results" --> INTERNAL
    SERVER -- "starts" --> DIALER
    DIALER -- "place call, send text" --> TW
    TW -- "live sound, call status" --> DIALER
    DIALER -- "someone picked up" --> CALL
    CALL --> CTX
    CALL --> AUDIO
    CALL --> AGENT
    AGENT <-- "speech, silence,<br/>hold, hang up" --> AUDIO
    AUDIO <--> AAI
    AGENT <--> OAI
    AUDIO --> LOGS
    BOT -.-> DUMMY
    PHONE -.-> DUMMY
    BOT -.-> CALL
    PHONE -. "uses bot.py's contactCall()" .-> BOT
    PHONE -. "line.py only" .-> DIALER
    PHONE -. "dials directly" .-> TW

    classDef outside fill:#e5e7eb,stroke:#6b7280,color:#111
    classDef webapp fill:#ede9fe,stroke:#7c3aed,color:#111
    classDef transport fill:#dbeafe,stroke:#2563eb,color:#111
    classDef audio fill:#dcfce7,stroke:#16a34a,color:#111
    classDef agent fill:#fef3c7,stroke:#d97706,color:#111
    class TW,AAI,OAI,REDIS outside
    class WORKER,DOMAIN,PG,RELAY,INTERNAL webapp
    class SERVER,PHONE,DIALER transport
    class AUDIO audio
    class AGENT agent
```

---

## 2. Inside `dialer/`: every file, and what it connects to

The numbers show one normal check-in call, in order. Arrows without a number are used at other times.

```mermaid
flowchart TB
    RS[("Redis streams<br/>voice:sos, voice:checkins")]
    RK[("Redis records<br/>dial, esc, locks")]
    WEB["web-service<br/>/internal/v1"]
    TW["Twilio"]
    CALLPY["call.py<br/>CheckInCall, ContactCall"]
    SCRIPTS["agent/facts.py, scripts.py"]

    subgraph srv["server.py: VoiceService"]
        LOOPS["Loops: events, sweep, catch-up"]
        subgraph d["dialer/"]
            CON["consumer.py<br/>Consumer, Triggers"]
            CHK["checkins.py<br/>CheckIns"]
            ESC["escalate.py<br/>Escalation"]
            PLA["place.py<br/>Dialer"]
            LIN["line.py<br/>TwiML, signature check"]
            STR["stream.py<br/>PhoneStream"]
            WHK["webhooks.py<br/>status, voicemail"]
            FIN["finish.py<br/>Finaliser"]
            RES["results.py<br/>one result"]
            STO["store.py<br/>DialStore"]
            API["api.py<br/>NightShiftApi"]
        end
    end

    RS -- "1. checkin.due" --> CON
    CON -- "2. call()" --> CHK
    CHK -- "3. claim, read journey" --> API
    CHK -- "4. place()" --> PLA
    PLA -- "5. intend(): save the plan" --> STO
    PLA -- "6. streamTwiml()" --> LIN
    PLA -- "7. calls.create" --> TW
    TW -- "8. ringing, answered" --> WHK
    TW -- "9. picked up: sound" --> STR
    STR -- "10. openStream()" --> LIN
    STR -- "11. run the conversation" --> CALLPY
    CALLPY -- "12. agent's result" --> STR
    STR -- "13. finish()" --> FIN
    FIN -- "14. checkInOutcome()" --> RES
    FIN -- "15. report()" --> CHK

    LOOPS --> CON
    LOOPS -- "every 30 s: sweep()" --> CHK
    LOOPS -- "every 15 s: reconcile()" --> FIN
    LOOPS -- "every 15 s: resume()" --> ESC
    CON -- "SOS: sos()" --> ESC
    CON -- "journey changed" --> CALLPY
    CHK -- "help, or last call missed:<br/>decide(), notify()" --> ESC
    ESC -- "text(), place()" --> PLA
    ESC -. "same words as the call" .-> SCRIPTS
    WHK -- "call ended: finish()" --> FIN
    WHK -- "voicemail result" --> CALLPY
    FIN -- "contactCalled()" --> ESC
    FIN -. "look(), recover()" .-> PLA

    STO <--> RK
    API <--> WEB
    STR -.-> STO
    STR -.-> API
    WHK -.-> STO
    FIN -.-> STO
    FIN -.-> API
    ESC -.-> STO
    ESC -.-> API

    classDef outside fill:#e5e7eb,stroke:#6b7280,color:#111
    classDef start fill:#fee2e2,stroke:#dc2626,color:#111
    classDef rules fill:#fef3c7,stroke:#d97706,color:#111
    classDef phone fill:#dbeafe,stroke:#2563eb,color:#111
    classDef endc fill:#dcfce7,stroke:#16a34a,color:#111
    classDef mem fill:#ede9fe,stroke:#7c3aed,color:#111
    class RS,RK,WEB,TW,CALLPY,SCRIPTS outside
    class LOOPS,CON start
    class CHK,ESC rules
    class PLA,LIN,STR,WHK phone
    class FIN,RES endc
    class STO,API mem
```

In this diagram the colours show each file's role: red starts work, yellow holds the rules, blue handles the phone line, green ends calls, and purple stores or sends data.

Steps 8 and 13 can overlap. Twilio's "call ended" message and the end of the conversation both call `finish()`, and whichever comes when everything is known does the work.

---

## 3. Inside one call: `call.py`, `audio/` and `agent/`

```mermaid
flowchart TB
    IN["transport.input()<br/>sound from the phone"]
    OUT["transport.output()<br/>sound to the phone"]
    AAI["AssemblyAI"]
    OAI["OpenAI"]
    CALL["call.py<br/>Call.build()"]

    subgraph audio["audio/ (layer 2)"]
        subgraph pipe["pipeline/: the live parts"]
            LAYER["layer.py<br/>AudioProcessing"]
            BUILD["builders.py<br/>creates the parts"]
            CONTROL["control.py<br/>greet, silence, end call"]
            STT["stt.py<br/>speech to text"]
            GUARD["guard.py<br/>danger words, voicemail"]
            TURN["turn.py<br/>when a turn starts"]
            TTS["text to speech<br/>(built by builders.py)"]
            OBS["observer.py<br/>log, played words, delays"]
            HOOKS["hooks.py<br/>callbacks"]
            STATE["state.py<br/>AudioState"]
        end
        subgraph logic["logic/: pure decisions"]
            DEC["decision.py<br/>uses echo, emergency, text"]
            CALLER["caller.py"]
            SIL["silence.py"]
            LAT["latency.py"]
        end
        SET["settings/<br/>audio.py, presets.py, words.py"]
    end

    subgraph agent["agent/ (layer 3)"]
        SVC["service.py<br/>LangGraphLLMService"]
        FACTS["facts.py<br/>what we know"]
        GRAPH["graph.py<br/>contact alert flow"]
        CGRAPH["checkin/graph.py<br/>check-in flow"]
        CWORDS["checkin/answers.py, scripts.py"]
        STAGES["agents/<br/>greeting, briefing, qa, closing"]
        BASE["agents/base.py<br/>Turn: say, ask, end"]
        IDENT["identity.py<br/>who is speaking?"]
        TEXTS["scripts.py, prompts.py, tools.py"]
        SAFE["safety.py<br/>checks every sentence"]
    end

    CALL --> LAYER
    CALL --> FACTS
    CALL --> SVC
    LAYER --> BUILD
    LAYER --> CONTROL
    BUILD -.-> SET

    IN == "1" ==> STT
    STT <--> AAI
    STT == "2" ==> GUARD
    GUARD == "3" ==> TURN
    TURN == "4. finished turn" ==> SVC
    SVC == "5" ==> GRAPH
    SVC == "5" ==> CGRAPH
    GRAPH == "6" ==> STAGES
    STAGES == "7" ==> BASE
    CGRAPH == "7" ==> BASE
    BASE <--> OAI
    BASE == "8" ==> SAFE
    SAFE == "9. checked sentence,<br/>back through service.py" ==> TTS
    TTS <--> AAI
    TTS == "10" ==> OUT

    GUARD --> DEC
    TURN --> DEC
    GUARD --> CALLER
    GUARD -- "danger flag" --> CONTROL
    CONTROL --> SIL
    CONTROL --> HOOKS
    HOOKS -- "call started, silence" --> SVC
    CONTROL --> STATE
    OBS --> STATE
    OBS --> LAT
    STATE -. "danger, played words" .-> SVC
    SVC -- "hold, hang up" --> CONTROL
    FACTS --> SVC
    GRAPH --> IDENT
    STAGES -.-> IDENT
    STAGES -.-> TEXTS
    CGRAPH -.-> CWORDS

    classDef outside fill:#e5e7eb,stroke:#6b7280,color:#111
    classDef transport fill:#dbeafe,stroke:#2563eb,color:#111
    classDef audio fill:#dcfce7,stroke:#16a34a,color:#111
    classDef agent fill:#fef3c7,stroke:#d97706,color:#111
    class AAI,OAI,CALL outside
    class IN,OUT transport
    class LAYER,BUILD,CONTROL,STT,GUARD,TURN,TTS,OBS,HOOKS,STATE,DEC,CALLER,SIL,LAT,SET audio
    class SVC,FACTS,GRAPH,CGRAPH,CWORDS,STAGES,BASE,IDENT,TEXTS,SAFE agent
```

The thick arrows follow one spoken sentence from the phone, through the bot, and back. Two things are simplified: Pipecat's own turn collector sits between `guard.py` and `service.py` and uses `turn.py`, and fixed lines from the scripts skip `safety.py`.

---

## 4. The main flow over time: missed calls, then the contact

```mermaid
sequenceDiagram
    autonumber
    participant W as web-service
    participant CH as checkins.py
    participant P as place.py
    participant T as Twilio
    participant F as webhooks.py + finish.py
    participant E as escalate.py
    participant S as stream.py + call.py

    loop Until answered, or no attempts are left
        W->>CH: check-in is due (event or sweep)
        CH->>W: claim, read journey
        CH->>P: place(traveller)
        P->>T: call the traveller
        T-->>F: no answer
        F->>CH: report(no_answer)
        CH->>W: outcome (last attempt: after step 9)
        Note over W: waits retry_gap_min
    end
    CH->>E: last attempt missed: decide()
    E->>W: mark journey escalated
    CH->>E: notify()
    E->>P: text(contact)
    P->>T: send text
    E->>P: place(contact)
    P->>T: call the contact
    T->>S: contact picked up, sound connected
    S->>S: greeting, briefing, questions, closing
    S->>F: conversation ended
    F->>W: contact_called, with the result
    F->>E: contactCalled(result)
    Note over E: Reached: done.<br/>Not reached: call again after 2 min, 3 calls at most
```
