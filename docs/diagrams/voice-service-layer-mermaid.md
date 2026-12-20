# NightShift voice service layer: Mermaid diagrams

**Status: proposed.** These designs were agreed in the project chat and are not in the build spec yet. Pieces that already exist in the spec are marked "(spec)". The same components are drawn in Section 4b of [`nightshift-process-flow.excalidraw`](nightshift-process-flow.excalidraw).

Shared rules that apply to every diagram below:

- The voice service writes only through `/internal/v1`, with `Idempotency-Key = call_sid + action`. If the API is down it retries locally with backoff; escalation retries aggressively and is never dropped.
- The voice service has shared **read** access to the database at most. It never writes it.
- Every stream event carries `event_id, type, journey_id, check_in_id, version, occurred_at`. Consumers are idempotent on `event_id`.

Note: the spec makes `POST /checkins/{id}/outcome` idempotent on `(id, attempt, status)`. The `call_sid + action` key is an extra header-level guard proposed for all voice-service writes.

---

## 1. Event-driven trigger

```mermaid
flowchart LR
    subgraph WEB["Web app (spec)"]
        TX["Journey change<br/>+ outbox_events row<br/>same transaction"]
        API["/internal/v1 API"]
        DB[("Postgres")]
    end

    subgraph BUS["Redis (proposed)"]
        SOS[["Stream voice:sos<br/>read first"]]
        CHK[["Stream voice:checkins"]]
    end

    subgraph VOICE["Voice service (proposed)"]
        RELAY["Outbox relay<br/>XADD, set delivered_at"]
        SCHED["Scheduler<br/>due_at reached:<br/>XADD checkin.due"]
        WORK["Voice workers<br/>consumer group XREADGROUP"]
        DEDUPE{"event_id<br/>seen before?"}
        GATE["Concurrency gate"]
        SWEEP["Sweeper every 30-60 s<br/>GET /checkins/due"]
    end

    TWILIO(["Twilio call"])

    TX --> DB
    DB -. "new outbox rows" .-> RELAY
    RELAY --> CHK
    RELAY -- "sos.requested" --> SOS
    SCHED --> CHK
    SOS --> WORK
    CHK --> WORK
    WORK --> DEDUPE
    DEDUPE -- "yes" --> ACK1["XACK, do nothing"]
    DEDUPE -- "no" --> GATE
    GATE --> CLAIM["POST /checkins/{id}/claim<br/>with lease (spec)"]
    SWEEP -. "missed check-ins" .-> CLAIM
    CLAIM -- "409 taken" --> ACK2["XACK, another worker has it"]
    CLAIM -- "claimed" --> CTX["GET /journeys/{id}/call-context (spec)"]
    CTX --> OK{"journey active and<br/>check-in not superseded?"}
    OK -- "no" --> SKIP["skip, XACK"]
    OK -- "yes" --> START["POST /checkins/{id}/started (spec)"]
    START --> TWILIO
    TWILIO --> OUT["POST /checkins/{id}/outcome (spec)"]
    OUT --> ACK3["XACK stream entry"]
    CLAIM & CTX & START & OUT --- API
```

---

## 2. Session cache (Redis, keyed by call_sid)

```mermaid
flowchart TB
    CTX["GET /journeys/{id}/call-context<br/>(once, before dialling)"] --> LOAD["HSET session:{call_sid}"]

    subgraph CACHE["session:{call_sid} (expires ~15 min after the call ends)"]
        U["user<br/>name, language, voice, phone"]
        J["journey<br/>id, version, origin, destination, ETA,<br/>travel_mode, last_confirmed_checkin, recent_events"]
        C["call<br/>check_in_id, attempt, retry_policy, purpose"]
        E["contact<br/>name, phone, relationship, consent"]
        L["live state<br/>transcript, detected_intent,<br/>agent_step, help_asked"]
    end

    LOAD --> CACHE
    CACHE <--> AGENT["Pipecat call agent<br/>reads and writes every turn"]
    AGENT --> ESC{"needs escalation?"}
    ESC -- "no" --> AGENT
    ESC -- "yes" --> REREAD["Re-read from API:<br/>consent + journey status<br/>(never trusted from cache)"]
    REREAD --> GO["POST /journeys/{id}/escalate"]
    END(["Call ends"]) --> TTL["EXPIRE session:{call_sid} 900"]
```

```mermaid
sequenceDiagram
    participant W as Voice worker
    participant R as Redis
    participant A as Internal API
    participant T as Twilio
    W->>A: GET /journeys/{id}/call-context
    A-->>W: user, journey, call, contact
    W->>T: create call
    T-->>W: call_sid
    W->>R: HSET session:{call_sid} ...
    loop every turn
        W->>R: HGET / HSET live state
    end
    W->>A: GET call-context again (consent, status) before escalation
    T-->>W: status callback: completed
    W->>R: EXPIRE session:{call_sid} 900
```

---

## 3. Queue vs polling, in plain words

The **queue** is a doorbell: it rings the moment a call is due, so calls start on time. **Polling** is walking to the mailbox every 30 to 60 seconds to check: slower, but it still finds anything the doorbell missed (Redis restarted, a worker crashed, an event was lost). NightShift uses **both**. Because both paths go through the same atomic claim, a check-in can never be called twice.

```mermaid
flowchart LR
    DUE(["A check-in is due"])
    DUE -- "fast path: seconds" --> Q["Queue (Redis Stream)<br/>doorbell rings"]
    DUE -- "safety net: up to 60 s" --> P["Sweeper poll<br/>checks the mailbox"]
    Q --> CLAIM{"Atomic claim<br/>first one wins"}
    P --> CLAIM
    CLAIM -- "won" --> CALL(["Place the call"])
    CLAIM -- "already claimed" --> NOOP["Do nothing"]
```

| | Queue only | Polling only | Hybrid (chosen) |
|---|---|---|---|
| Speed | Instant | Up to one poll interval late | Instant |
| Lost events | Missed if Redis drops them | Never | Never |
| Load on API | Low | Constant | Low (slow poll) |

---

## 4. Call lifecycle and retries

```mermaid
stateDiagram-v2
    [*] --> claimed: claim with lease
    claimed --> dialling: POST started {call_sid}
    dialling --> ringing: Twilio "ringing"
    ringing --> in_call: answered, AMD = human
    ringing --> missed: no-answer / busy
    ringing --> missed: AMD = machine (voicemail counts as missed)
    dialling --> call_failed: failed
    in_call --> confirmed_safe: "I'm safe"
    in_call --> help_requested: "I need help"
    in_call --> uncertain: unclear answer
    missed --> retry_check
    call_failed --> retry_check
    uncertain --> retry_check
    retry_check --> waiting: attempt < retry_attempts
    waiting --> dialling: after retry_gap_min, attempt + 1
    retry_check --> escalate: retries used up
    help_requested --> escalate: SOS skips retries
    escalate --> sms_contact: SMS first
    sms_contact --> call_contact: escalation_preference = sms_then_call
    sms_contact --> [*]: sms_only
    call_contact --> [*]
    confirmed_safe --> [*]: wait for next check-in
```

Proposed mapping from Twilio to the spec's outcomes (raw Twilio status and AMD result go in `outcome_detail`):

| Twilio signal | Outcome written |
|---|---|
| `completed`, AnsweredBy human | conversation result: `confirmed_safe`, `help_requested` or `uncertain` |
| `no-answer`, `busy` | `no_answer` |
| AnsweredBy `machine_*` / voicemail | `no_answer` |
| `failed` | `failed` (or `unreachable` when the number cannot be reached) |

---

## 5. Mid-call updates

```mermaid
sequenceDiagram
    participant Web as Web app
    participant OB as outbox_events
    participant R as Redis Stream
    participant W as Worker holding the call
    participant C as session:{call_sid}
    participant T as Twilio
    Web->>OB: journey.updated or journey.cancelled (same transaction)
    OB->>R: relay XADD
    R->>W: event for journey_id
    alt journey.cancelled
        W->>T: say goodbye, end call
        W->>Web: POST outcome (skipped), Idempotency-Key = call_sid + end
    else journey.updated
        W->>Web: GET call-context
        W->>C: refresh ETA, version, events
        Note over W,C: agent uses the new values on its next turn
    end
    W->>R: XACK
```

---

## 6. Concurrency and rate limits

```mermaid
flowchart TB
    EV(["Due check-in event"]) --> G1{"Global slot free?<br/>Redis semaphore<br/>MAX_CONCURRENT_CALLS"}
    G1 -- "no" --> WAIT["Leave unacked,<br/>retry in a few seconds"]
    WAIT --> G1
    G1 -- "yes" --> G2{"User already on a call?<br/>SET lock:user:{id} NX"}
    G2 -- "yes" --> WAIT
    G2 -- "no" --> G3{"Pacing OK?<br/>calls per second cap,<br/>retry spacing per number"}
    G3 -- "no" --> WAIT
    G3 -- "yes" --> CALL(["Place call"])
    CALL --> REL["Release slot + user lock<br/>when the call ends"]
    SOS(["SOS event"]) -- "jumps the queue" --> G2
```

- **Max parallel calls**: one global cap so Twilio and the agent pipeline are never overloaded.
- **One active call per user**: the per-user lock expires with the call, so a crash cannot block a traveller forever.
- **Spacing**: cap calls per second and never burst one number, to avoid carrier spam blocking. SOS skips the queue but still respects the per-user lock.
