# NightShift: Microservice Split (Web App Service and Voice Service)

**Version:** v1, 20 Dec 2026
**Owner:** shivansh
**Status:** Draft. The split itself is agreed in the project chat. Anything not already in the build spec or tech stack doc is tagged **(proposed)**.
**Applies to:** iteration 2 (web app) and iteration 3 (real phone calls), with the hooks iteration 4 (consent) plugs into.
**Related docs:** `NightShift-WebApp-Build-Spec.md` (cited as "spec §n"), `NightShift-Tech-Stack.md` (cited as "stack §n"), `NightShift-Product-Ideation.md`, [`../diagrams/nightshift-process-flow.md`](../diagrams/nightshift-process-flow.md), [`../diagrams/voice-service-layer-mermaid.md`](../diagrams/voice-service-layer-mermaid.md).

> **How to use this file:** read §1 to §3 for the shape of the system, then §4 and §5 for what each service builds, and §6 for the contracts both teams must agree on before writing code. §7 is the ownership matrix and §8 lists what is still open.

---

## 0. The one-paragraph summary

NightShift runs as two services. The **web app service** is the source of truth: it owns users, contacts, journeys, the check-in schedule, the event log, every safety rule and the database. The **voice service** (the spec calls it the "calling service") owns phone calls and audio: it reacts to "a check-in is due", places the Twilio call, runs the in-call voice agent, decides when to retry and escalate, and writes every result back through the web app's internal API. The voice service never writes the database. A transactional outbox plus Redis Streams wakes the voice service up in seconds, and a slow sweeper catches anything the stream missed. Both paths go through the same atomic claim, so a check-in is never called twice.

### Decisions already made

| Decision | What it means | Source |
|---|---|---|
| Web app is the source of truth | All journey rules live in `app/domain`; the voice service reads journeys and writes outcomes back | spec §0 rule 4, §7 |
| Database access | Voice service has **read access at most**; every write goes through `/internal/v1` | Project chat (spec §7 already says "never edits journey fields directly") |
| Trigger design | Transactional outbox + Redis Streams as the wake-up bus + sweeper safety net, with a lease claim | Project chat **(proposed)**; outbox table and lease claim are in spec §4.1 and §7 |
| Agent layer | **LangGraph inside Pipecat**, built for the contact alert call | [`Agent-Processing-Layer.md`](Agent-Processing-Layer.md) §2 |
| Queue vs polling | Hybrid for now; revisited after all layers are discussed | Project chat; spec §14 recommends polling + outbox pull |

---

## 1. System context

Who talks to whom. Solid lines are in the spec; dotted lines are **(proposed)**.

```mermaid
flowchart LR
    TRAV(["Traveller<br/>browser or phone"])
    CONTACT(["Trusted contact<br/>phone"])

    subgraph VERCEL["Vercel"]
        FE["Next.js frontend<br/>dashboard, forms, voice panel"]
    end

    subgraph RENDER_WEB["Render: web app service"]
        WEBAPI["FastAPI<br/>/api/v1 public REST<br/>/ws/voice browser agent<br/>/internal/v1 service API"]
        TICK["Scheduler / outbox relay<br/>worker"]
    end

    PG[("Postgres<br/>owned by web app")]
    REDIS[("Redis<br/>Streams + session cache<br/>(proposed)")]

    subgraph RENDER_VOICE["Render: voice service"]
        VOICE["Trigger consumer<br/>call orchestration<br/>Pipecat call agent<br/>Twilio webhooks"]
    end

    TWILIO["Twilio<br/>Voice, Media Streams, SMS"]
    LLM["OpenAI gpt-6-luna"]
    SPEECH["STT / TTS providers<br/>Sarvam, AssemblyAI,<br/>Smallest AI, ElevenLabs"]
    LF["Langfuse"]

    TRAV -- "HTTPS + cookies" --> FE
    FE -- "REST + SSE" --> WEBAPI
    FE -- "WebSocket, protobuf" --> WEBAPI
    WEBAPI --> PG
    TICK --> PG
    TICK -. "XADD" .-> REDIS
    REDIS -. "XREADGROUP" .-> VOICE
    VOICE -- "service token" --> WEBAPI
    VOICE -. "session:{call_sid}" .-> REDIS
    VOICE -- "calls.create, SMS" --> TWILIO
    TWILIO -- "status callbacks,<br/>Media Stream WS" --> VOICE
    TWILIO -- "PSTN call" --> TRAV
    TWILIO -- "SMS + call" --> CONTACT
    WEBAPI --> LLM
    VOICE --> LLM
    WEBAPI --> SPEECH
    VOICE --> SPEECH
    WEBAPI --> LF
    VOICE --> LF
```

Notes:
- Both services use the same Pipecat pipeline shape (stack §2.1). The web app runs it with `ProtobufFrameSerializer` for the browser; the voice service runs it with `TwilioFrameSerializer` for phone calls.
- Hosting follows stack §4: both backends on Render paid instances (free instances sleep and would miss check-ins), frontend on Vercel. Running the voice service as a **separate Render service** with its own Redis is **(proposed)**; the stack doc's §2.3 originally pictured one FastAPI service, and the spec §3 diagram already draws the calling service as separate.

---

## 2. Responsibility map

```mermaid
flowchart TB
    subgraph WEB["WEB APP SERVICE: source of truth"]
        direction TB
        W1["Auth and users<br/>sign-up, sessions, profile,<br/>contacts, consent (iter 4)"]
        W2["Journey domain layer<br/>create, confirm, modify, cancel, complete<br/>state machine, version, event log"]
        W3["Check-in schedule<br/>generate, recompute,<br/>superseded rows"]
        W4["Scheduler + outbox<br/>outbox_events in same tx<br/>relay to Redis, checkin.due"]
        W5["Internal API /internal/v1<br/>service token, claim + lease,<br/>call-context, outcome, escalate,<br/>events, idempotency"]
        W6["Web voice agent<br/>/ws/voice, browser drafting"]
        W7["Dashboard REST + SSE"]
        W8["SOS from the app<br/>event + outbox row"]
        W9["Migrations + DB ownership"]
    end

    subgraph SHARED["SHARED CONTRACTS"]
        S1["Event schema"]
        S2["Internal API spec + token"]
        S3["Outcome status values"]
    end

    subgraph VOICE["VOICE SERVICE: calls and audio"]
        direction TB
        V1["Trigger consumer<br/>consumer group, SOS first,<br/>dedupe, sweeper"]
        V2["Call orchestration<br/>lease, re-read context, skip,<br/>place call, concurrency, spacing"]
        V3["Call lifecycle<br/>status callbacks, AMD,<br/>retry timing, escalate decision"]
        V4["Session cache<br/>Redis, keyed by call_sid"]
        V5["Audio pipeline<br/>STT, turns, interruptions,<br/>backchannels, TTS, 8 kHz"]
        V6["Transport<br/>test page WS, Twilio serializer,<br/>hang-up, human transfer"]
        V7["Agent layer<br/>LangGraph inside Pipecat"]
        V8["Escalation execution<br/>SMS, then call contact,<br/>notes written back"]
        V9["Mid-call updates"]
        V10["Write-back client<br/>idempotency keys, retry queue"]
        V11["Observability<br/>Langfuse, metrics"]
    end

    W4 --> S1
    S1 --> V1
    W5 --- S2
    S2 --- V10
    S3 --- W5
    S3 --- V3
```

The rule of thumb: **if it decides what a journey is, it belongs to the web app. If it touches a phone line or an audio frame, it belongs to the voice service.** The one judgement call that sits in the voice service is *when* to escalate, because it depends on call signals (no answer, voicemail, "I need help") that only the voice service sees. The web app still records the escalation and enforces that only `/internal/v1/journeys/{id}/escalate` can set `escalated` (spec §9 rule 6).

---

## 3. End-to-end: one check-in from schedule to outcome

This is the long version of the trigger in [`voice-service-layer-mermaid.md` §1](../diagrams/voice-service-layer-mermaid.md), with each step assigned to its owner. The short version is in section 4 of [`nightshift-process-flow.md`](../diagrams/nightshift-process-flow.md).

```mermaid
sequenceDiagram
    autonumber
    participant SCH as Web: scheduler
    participant OB as Web: outbox_events
    participant RS as Redis Stream
    participant VW as Voice: worker
    participant API as Web: /internal/v1
    participant RC as Redis session cache
    participant TW as Twilio
    participant TR as Traveller phone

    SCH->>OB: due_at reached, insert checkin.due (proposed)
    OB->>RS: relay XADD voice:checkins, set delivered_at
    RS->>VW: XREADGROUP (consumer group voice-workers)
    VW->>VW: dedupe on event_id, pass concurrency gate
    VW->>API: POST /checkins/{id}/claim {worker_id, lease_sec}
    API-->>VW: 200 claimed (or 409 taken, then XACK and stop)
    VW->>API: GET /journeys/{id}/call-context
    API-->>VW: traveller, journey, contact, retry policy, version
    VW->>VW: skip if journey not active or check-in superseded
    VW->>TW: calls.create with TwiML Connect Stream + Parameters
    TW-->>VW: call_sid
    VW->>API: POST /checkins/{id}/started {call_sid}
    VW->>RC: HSET session:{call_sid}
    TW->>TR: ring
    TW->>VW: status callback ringing, then answered + AMD human
    TW->>VW: Media Stream websocket opens
    loop every turn
        VW->>RC: read and write live state
        VW->>TR: "Hi, it's NightShift. Are you safe?"
        TR->>VW: "Yes, almost home"
    end
    VW->>TW: EndFrame, serializer hangs up
    TW->>VW: status callback completed
    VW->>API: POST /checkins/{id}/outcome {confirmed_safe, attempt, call_sid}
    API-->>VW: 200 (idempotent)
    VW->>RC: EXPIRE session:{call_sid} 900
    VW->>RS: XACK
```

Spec rules this flow keeps (spec §7): the voice service re-reads `call-context` before every call and skips if the journey is no longer `active` or the check-in was `superseded`; outcome writes after a journey is completed or cancelled are stored on the check-in but don't change journey status; every internal call writes `actor="calling_service"` on its events.

---

## 4. Web app service (source of truth)

Repository: `nightshift-webapp/` as laid out in spec §3.1. Everything in this section is in the spec unless tagged.

### 4.1 Auth and users

- First-party FastAPI auth behind an `AuthProvider` interface (Argon2 hashes, 15-minute access JWT, 30-day rotating refresh token, `HttpOnly` cookies, CSRF double-submit, rate-limited sign-in). Supabase Auth or Clerk can be swapped in (spec §2.1).
- Owns `users`, `auth_sessions`, `voice_session_tokens`, `emergency_contacts`, `journey_defaults` (spec §4.1).
- Consent lifecycle (`consent_status`, iteration 4) lives here. The voice service only ever *reads* consent, through `call-context`, and re-reads it at escalation time (§5.4).
- `is_escalation_eligible(contact)` is the single gate; it returns `True` while `consent_status` is `NULL`, so iteration 4 changes one function (spec §9 rule 3).

### 4.2 Journey domain layer

All journey logic is in `app/domain/journeys.py`. REST routes, browser voice tools and the internal API all call it; no rules in route handlers or Pipecat tool functions (spec §0 rule 2).

- **Operations:** `create_draft`, `update_draft`, `confirm_journey`, `cancel_journey`, `complete_journey`, `propose_changes`, `apply_proposal`, `reject_proposal`, `revert_last_change` (spec §5.2, §5.3).
- **Version counter:** `journeys.version` +1 on every change, optimistic concurrency with `If-Match` / `base_version`, `409` with the current journey on mismatch (spec §6).
- **Event log:** `journey_events` is append-only, with `provenance` and `actor` kept apart (spec §4.1). The voice service appends notes through `POST /internal/v1/journeys/{id}/events`, never directly.

Journey state machine (spec §4.2), drawn here for reference because the voice service must respect it:

```mermaid
stateDiagram-v2
    [*] --> draft: form or voice
    draft --> scheduled: confirm, start_at in future
    draft --> active: confirm, start_at now or past
    draft --> [*]: discard or 30 min expiry
    scheduled --> active: ticker, start_at reached
    scheduled --> cancelled: cancel
    active --> completed: "I'm home" + confirm
    active --> cancelled: cancel
    active --> escalated: voice service via /internal/v1 only
    escalated --> completed: traveller completes
    escalated --> cancelled: traveller cancels
    completed --> [*]
    cancelled --> [*]
```

Every transition writes a `journey_events` row and bumps `version` in the same transaction. Only one `active` journey per user.

### 4.3 Check-in schedule generation and recompute

- **On confirm:** `due_at[i] = start_at + i * checkin_interval_min` for `i = 1..checkin_count`, capped at `expected_arrival_at + checkin_interval_min` (spec §4.3).
- **On ETA extension:** keep confirmed and in-flight rows, mark future `pending` rows `superseded`, regenerate the remaining count over the new window, write `checkins.rescheduled` to the outbox.
- **Pause ("don't call me for N minutes"):** supersede `pending` rows inside the window and put one row at the window end.
- **Complete or cancel:** `pending` and `claimed` rows become `skipped`.
- **Retries are not rows.** The voice service handles them with `retry_attempts` and `retry_gap_min` from the journey, incrementing `attempt` on the same check-in (spec §4.1, §4.3).

```mermaid
flowchart LR
    C1["confirm_journey()"] --> GEN["generate check_ins<br/>seq 1..count, status pending"]
    X1["extend_eta / set_arrival"] --> SUP["mark future pending rows<br/>superseded"]
    SUP --> REGEN["regenerate remaining count<br/>over new window"]
    P1["pause_checkins N min"] --> MOVE["supersede rows in window,<br/>one row at window end"]
    E1["complete / cancel"] --> SKIP["pending + claimed rows<br/>become skipped"]
    GEN & REGEN & MOVE & SKIP --> TXN["same transaction:<br/>journey_events row,<br/>version + 1,<br/>outbox_events row"]
```

### 4.4 Scheduler and outbox

The spec already has the `outbox_events` table (topics `journey.updated`, `journey.cancelled`, `checkins.rescheduled`, `sos.requested`) written in the same transaction as each change, and a 30-second Postgres-backed ticker that activates scheduled journeys and expires drafts (spec §4.1, §4.2, §13). This doc adds, **(proposed)**:

1. **`checkin.due` topic.** The ticker also finds `pending` check-ins on `active` journeys with `due_at <= now` and writes one `checkin.due` outbox row per `(check_in_id, attempt)`. A unique index on that pair stops duplicates if two ticks overlap.
2. **Outbox relay.** A loop in the same worker reads undelivered rows (`delivered_at IS NULL`, oldest first, `FOR UPDATE SKIP LOCKED`), does `XADD` to Redis, then sets `delivered_at`. If Redis is down the rows wait; nothing is lost because Postgres holds them.
3. **Two streams.** `sos.requested` goes to `voice:sos`; everything else goes to `voice:checkins`. The voice service reads `voice:sos` first.
4. **Single runner.** The ticker and relay run in a Render background worker, or in-process with a Postgres advisory lock so only one instance runs them (spec §13).

```mermaid
flowchart TB
    subgraph TX["One Postgres transaction (spec)"]
        CH["journey change<br/>(domain function)"]
        EV["journey_events row"]
        VER["version + 1"]
        OBX["outbox_events row"]
        CH --> EV --> VER --> OBX
    end

    TICK["Ticker every 30 s (spec)<br/>scheduled to active,<br/>expire drafts + proposals"]
    DUE["Ticker also: due check-ins<br/>insert checkin.due<br/>(proposed)"]
    TICK --> DUE --> OBX

    RELAY["Outbox relay (proposed)<br/>SELECT undelivered<br/>FOR UPDATE SKIP LOCKED"]
    OBX -.-> RELAY
    RELAY --> Q{"topic?"}
    Q -- "sos.requested" --> SOS[["XADD voice:sos"]]
    Q -- "everything else" --> CHK[["XADD voice:checkins"]]
    SOS & CHK --> MARK["SET delivered_at"]
    RELAY -- "Redis down" --> HOLD["rows stay undelivered,<br/>retry next loop"]
```

Ticker precision: with a 30 s tick a call can start up to 30 s late. That is fine for a 15-minute interval, but see open question Q4 for tightening it.

### 4.5 Internal API (`/internal/v1`)

Service bearer token from `INTERNAL_API_TOKENS` (two accepted at once for rotation), not exposed via CORS, documented in `docs/INTERNAL_API.md` (spec §7). Full contract in §6.2. Key behaviours:

- **Claim and lease:** `POST /checkins/{id}/claim` uses `SELECT … FOR UPDATE SKIP LOCKED`; `409` if taken; an expired lease returns the row to `pending`.
- **call-context:** one read with everything the call agent needs, including `version`.
- **Outcome:** idempotent on `(id, attempt, status)` (spec). An `Idempotency-Key` header on every write is **(proposed)**, see §5.10.
- **Escalate:** the only way a journey becomes `escalated`.
- **Events:** voice notes like `contact_sms_sent`, `contact_called` go here.

### 4.6 Web voice agent

The browser voice agent stays in the web app: `/voice/sessions` issues a 60-second one-time token, `/ws/voice` runs a Pipecat pipeline with `FastAPIWebsocketTransport` + `ProtobufFrameSerializer` at 16 kHz, and its tools (`get_traveller_context`, `update_journey_draft`, `resolve_time`, `request_on_screen_confirmation`, `propose_journey_changes`, `revert_last_change`, `request_sos`) call `app/domain` (spec §8). It only fills drafts; a spoken "yes" never confirms.

Why it stays here and doesn't move to the voice service: it is a thin UI helper over the domain layer, it authenticates with the user's session, and it needs the RTVI messages that drive the on-screen draft card. Moving it would mean the voice service writing drafts, which breaks the write rule.

### 4.7 Dashboard REST and SSE

`/api/v1/journeys*` for the dashboard, and `GET /journeys/{id}/stream` (SSE) pushes every change so the dashboard updates within 2 seconds when a phone call changes the journey (spec §6, M4). Outcomes and escalations written by the voice service reach the dashboard through this stream, because they go through the same domain functions.

### 4.8 SOS from the app

`POST /api/v1/journeys/{id}/sos` writes a `help_requested` event and a `sos.requested` outbox row, and returns honest copy (spec §6): who is being alerted, or that nobody can be, and to call 112. The web app **texts the contact itself** and never places the call; the voice service picks up `sos.requested` from `voice:sos` and calls (§5.8).

### 4.9 Migrations and DB ownership

- Alembic migrations live only in the web app repo. The voice service has no migrations and no ORM models for these tables.
- If the voice service ever gets direct DB access, it is a **read-only Postgres role** limited to a few views (proposed; see Q1). The default is API-only.
- New tables this doc implies, all **(proposed)** and owned by the web app: an `idempotency_keys` table (key, endpoint, response hash, created_at, 24 h retention) for the header in §5.10.

---

## 5. Voice service (calls and audio)

**Built so far** in `voice-service/` in this repo: the audio pipeline (§5.5), the contact alert agent (§5.7), the event write-back (part of §5.10), and a script that places one call by hand (`phone.py`). The rest of §5 is design. Where this section and [`Outbound-Dialer.md`](Outbound-Dialer.md) differ (dedupe order, retries, locks, session cache, stream parameters), the dialer doc is newer and wins.

It is stateless apart from Redis; it can be scaled to N workers.

### 5.1 Trigger consumer

- Reads `voice:sos` and `voice:checkins` with `XREADGROUP` in consumer group `voice-workers`, `voice:sos` first on every loop (SOS priority).
- **Dedupe on `event_id`:** `SET seen:{event_id} 1 NX EX 86400`; if the key already exists, `XACK` and drop.
- **Version check:** if the event's `version` is older than the version already cached for an active call, drop it after `XACK`.
- **Pending entries:** entries a crashed worker read but never acked are reclaimed with `XAUTOCLAIM` after an idle timeout (for example 60 s).
- **Sweeper** every 30 to 60 s calls `GET /internal/v1/checkins/due?before=now` and pushes anything found into the same claim path. Because the claim is atomic, the stream and the sweeper can never both call the same check-in.

All of 5.1 is **(proposed)**; the spec's version is polling `/checkins/due` plus `GET /outbox` (spec §7, §14), which the sweeper keeps.

```mermaid
flowchart TB
    START(["loop"]) --> R1["XREADGROUP voice:sos<br/>COUNT 10, BLOCK 0"]
    R1 --> HAS{"SOS entries?"}
    HAS -- "yes" --> HANDLE
    HAS -- "no" --> R2["XREADGROUP voice:checkins<br/>COUNT 10, BLOCK 2000"]
    R2 --> HANDLE["for each entry"]
    HANDLE --> D{"SET seen:event_id NX<br/>succeeded?"}
    D -- "no, duplicate" --> ACK1["XACK, drop"]
    D -- "yes" --> T{"type?"}
    T -- "checkin.due" --> ORCH["Call orchestration 5.2"]
    T -- "sos.requested" --> ESC["Escalation 5.8"]
    T -- "journey.updated /<br/>journey.cancelled /<br/>checkins.rescheduled" --> MID["Mid-call updates 5.9"]
    ORCH & ESC & MID --> ACK2["XACK when handled"]
    ACK1 & ACK2 --> START

    SWEEP(["Sweeper every 30-60 s"]) --> DUE["GET /checkins/due"] --> ORCH
    XAC(["Every 60 s"]) --> XA["XAUTOCLAIM idle entries<br/>from dead workers"] --> HANDLE
```

### 5.2 Call orchestration

For each `checkin.due`:

1. **Concurrency gate (proposed):** global Redis semaphore `MAX_CONCURRENT_CALLS`; per-user lock `SET lock:user:{user_id} NX EX <call max>`; pacing cap on calls per second and a minimum gap per destination number. No slot means leave the entry unacked and try again in a few seconds. Details and diagram: [`voice-service-layer-mermaid.md` §6](../diagrams/voice-service-layer-mermaid.md).
2. **Claim:** `POST /checkins/{id}/claim {worker_id, lease_sec}`. `409` means another worker has it: `XACK` and stop.
3. **Re-read:** `GET /journeys/{id}/call-context`. Skip (post nothing, `XACK`) if the journey is not `active` or the check-in is `superseded` (spec §7).
4. **Place the call:** Twilio `calls.create` with TwiML `<Connect><Stream>` to the voice service websocket, passing `journey_id`, `user_id`, `check_in_id`, `attempt` as `<Parameter>` tags (stack §2.4). Request AMD and status callbacks for `initiated`, `ringing`, `answered`, `completed`.
5. **Mark started:** `POST /checkins/{id}/started {call_sid}` moves the row to `in_progress`.
6. **Cache:** load `session:{call_sid}` (§5.4) and map `active_call:journey:{journey_id} → call_sid, worker_id` **(proposed)** for mid-call routing.

Caller number: calls to Indian numbers must come from a **non-Indian** Twilio number; trial accounts can call only verified numbers; spacing avoids carrier spam blocks (stack §2.4).

### 5.3 Call lifecycle

Twilio status callbacks and Answering Machine Detection are the source of truth for "missed", not the bot (stack §2.4). The voice service maps them to outcome values (§6.3), decides on retries using `retry_attempts` and `retry_gap_min` from `call-context`, and decides when to escalate. This extends [`voice-service-layer-mermaid.md` §4](../diagrams/voice-service-layer-mermaid.md) with the API write at each step.

```mermaid
stateDiagram-v2
    [*] --> claimed: POST claim (lease)
    claimed --> dialling: calls.create, POST started
    dialling --> ringing: status ringing
    dialling --> failed_call: status failed
    ringing --> amd: answered
    ringing --> missed: no-answer or busy
    amd --> in_call: AnsweredBy human
    amd --> missed: AnsweredBy machine, voicemail counts as missed

    state in_call {
        [*] --> asking
        asking --> safe: "I'm safe"
        asking --> help: "I need help"
        asking --> unclear: no clear answer
        asking --> change: "give me 20 more minutes"
        change --> asking: POST changes source voice_call
    }

    in_call --> write_safe: safe
    in_call --> write_help: help
    in_call --> write_uncertain: unclear

    write_safe --> [*]: outcome confirmed_safe, wait for next check-in
    write_help --> escalate: outcome help_requested, SOS skips retries
    missed --> write_missed: outcome no_answer, attempt n
    failed_call --> write_failed: outcome failed or unreachable
    write_uncertain --> retry_check
    write_missed --> retry_check
    write_failed --> retry_check

    retry_check --> wait_gap: attempt less than retry_attempts
    wait_gap --> dialling: after retry_gap_min, attempt + 1, same check-in
    retry_check --> escalate: retries used up

    escalate --> recheck: re-read call-context, consent + status
    recheck --> [*]: journey no longer active, stop
    recheck --> escalation_exec: still active, POST escalate
    escalation_exec --> [*]: see 5.8
```

Retry timing **(proposed)**: after a missed attempt the worker writes the outcome, releases its slot, and puts `check_in_id:attempt+1` into a Redis sorted set `voice:retries` scored by `now + retry_gap_min`. A small loop pops due members into the same orchestration path. If Redis loses the set, the sweeper finds the check-in (see Q5 on how `/checkins/due` should return rows awaiting a retry).

Example (from the process flow doc): check-in #2 due 10:30, missed; retries at 10:33 and 10:36 with `retry_gap_min = 3`, `retry_attempts = 2`; both missed, escalate at about 10:36.

### 5.4 Session cache (Redis, keyed by `call_sid`)

**(proposed)** A Redis hash `session:{call_sid}`, loaded once from `call-context` before dialling, read and written by the agent every turn, and kept for about **15 minutes after the call ends** (`EXPIRE 900`) so late status callbacks and the outcome write can still read it. See also [`voice-service-layer-mermaid.md` §2](../diagrams/voice-service-layer-mermaid.md).

| Group | Fields | Source | Written by |
|---|---|---|---|
| user | `user_id`, display name, `preferred_language`, voice persona, phone (masked in logs) | call-context | load only |
| journey | `journey_id`, `version`, origin, destination, `expected_arrival_at`, `travel_mode`, last confirmed check-in, recent events | call-context, refreshed by mid-call updates | load, mid-call refresh |
| call | `check_in_id`, `attempt`, `retry_attempts`, `retry_gap_min`, purpose (`checkin`, `contact_alert`), `worker_id` | call-context + orchestration | orchestration |
| escalation contact | name, phone, relationship, `consent_status` | call-context | load only |
| live state | transcript (rolling), detected intent, agent step, `help_asked` flag | agent | agent, every turn |

```mermaid
flowchart LR
    CTX["GET call-context<br/>before dialling"] --> LOAD["HSET session:{call_sid}<br/>user, journey, call, contact"]
    LOAD --> LIVE["During the call"]
    LIVE --> AG["Agent reads every turn,<br/>writes transcript, intent,<br/>agent_step, help_asked"]
    MID["journey.updated event"] --> REF["re-read call-context,<br/>HSET journey fields + version"]
    REF --> LIVE
    AG --> NEEDESC{"escalate?"}
    NEEDESC -- "yes" --> RR["Re-read consent and<br/>journey status from API<br/>never trusted from cache"]
    NEEDESC -- "no" --> AG
    LIVE --> ENDCALL(["call ends"])
    ENDCALL --> TTL["EXPIRE 900<br/>about 15 min"]
    TTL --> GONE["key deleted,<br/>transcript kept only in<br/>outcome_detail + Langfuse"]
```

Rules:
- The cache is a convenience copy. The web app's Postgres is still the truth; consent and journey status are **re-read at escalation time**.
- Nothing from the cache is written back as journey data except through the internal API.
- Phone numbers are masked before anything is traced (spec §8.5).

### 5.5 Audio pipeline

> **As built** ([`Audio-Processing-Layer.md`](Audio-Processing-Layer.md)): AssemblyAI does both STT and TTS, and also decides when a turn ends, so there is no Silero VAD or smart turn. The LLM slot holds the LangGraph service. English only. The diagram below is the original plan.

Same cascaded shape as the browser agent, tuned for phone audio (stack §2.1, §2.4):

```mermaid
flowchart LR
    IN["Twilio Media Stream<br/>8 kHz mu-law"] --> SER["TwilioFrameSerializer<br/>decode"]
    SER --> VAD["Silero VAD +<br/>smart turn detection"]
    VAD --> STT["STT from env<br/>Sarvam saaras:v4 codemix<br/>default"]
    STT --> UAGG["user context<br/>aggregator"]
    UAGG --> LLM["OpenAILLMService<br/>gpt-6-luna<br/>reasoning_effort none"]
    LLM --> TTS["TTS from env<br/>Sarvam bulbul:v4-flash<br/>sample_rate 8000"]
    TTS --> OUT["TwilioFrameSerializer<br/>encode, send"]
    OUT --> AAGG["assistant context<br/>aggregator"]
    VAD -. "user starts talking" .-> INT["interruption:<br/>stop TTS, flush"]
    INT -.-> TTS
    STT -. "short 'hmm', 'haan'" .-> BC["backchannel filter:<br/>don't interrupt"]
```

- **8 kHz tuning:** set `audio_in_sample_rate` and `audio_out_sample_rate` to 8000 in `PipelineParams`; set `sample_rate=8000` on Sarvam TTS, which ignores the pipeline setting and can't emit mu-law (the serializer encodes) (stack §2.4, §3.1).
- **Interruptions and backchannels:** follow the `bot.py` pattern from iteration 1: a user speaking over the bot interrupts TTS, but short acknowledgements ("hmm", "okay", "haan") are treated as backchannels and don't cut the bot off. The exact thresholds are carried over from `bot.py`, not specified in the spec **(proposed to keep)**.
- **Re-run the STT/TTS bake-off** on real 8 kHz calls; phone-band audio changes rankings (stack §3.1).
- `gpt-6-luna` has no Realtime API, so no speech-to-speech path; function calling on Chat Completions needs `reasoning_effort="none"` (stack §2.2).

### 5.6 Transport

> **As built:** `WS /ws/twilio` with inline TwiML, in `voice-service/phone.py`. The browser test page is Pipecat's own, over WebRTC (`bot.py`), not `/ws/test`. The call status callback is in `server.py`. Text delivery results go to the web app, at `POST /api/v1/webhooks/twilio/sms`.

| Endpoint (proposed paths) | Purpose |
|---|---|
| `WS /ws/test` + `GET /test` | Browser test page with `ProtobufFrameSerializer`, to run the call agent without a phone (stack §2.1 iteration 1 pattern) |
| `POST /twilio/twiml` (or inline TwiML) | Returns `<Connect><Stream url="wss://…/ws/twilio">` with `<Parameter>`s |
| `WS /ws/twilio` | Media Streams; `parse_telephony_websocket` reads `call_data["body"]` |
| `POST /twilio/status` | Call status callbacks + AMD result |

- **Hang-up:** `TwilioFrameSerializer` hangs up on `EndFrame` / `CancelFrame` (needs `call_sid`, `account_sid`, auth token or API key) (stack §2.4).
- **Human transfer:** `TwilioFrameSerializer.InputParams(auto_hang_up=False)`; when the bot closes the websocket, `<Connect>` completes and the next TwiML verb runs, for example `<Dial>` to the trusted contact or a `<Conference>` for a warm handoff (stack §2.4; iteration 4).
- **Webhook security (proposed):** verify `X-Twilio-Signature` on every Twilio webhook.
- Local dev: expose `wss://` with ngrok or Cloudflare Tunnel (stack §4).

### 5.7 Agent layer

**Decided: LangGraph inside Pipecat** ([`Agent-Processing-Layer.md`](Agent-Processing-Layer.md)). The contact alert call is built; the check-in call is not. Every call agent must:

- Keep the journey state machine out of the agent; it stays in the web app.
- Only change journeys through internal API tools: `POST /journeys/{id}/changes` (`source="voice_call"`), `POST /proposals/{pid}/apply`, `POST /journeys/{id}/sos`.
- Keep in-call step and intent in the session cache (§5.4), so a worker restart can tell where the call was.
- Respect the same confirmation policy as the web (spec §5.3): contact and location-sharing changes always need a spoken confirmation on the call.

Call flows: contact alert call (built), check-in call (next), (iteration 4) inbound trusted-contact assistant.

### 5.8 Escalation execution

The voice service decides to escalate (retries used up, or "I need help", or `sos.requested`) and then carries it out. The web app records each step.

```mermaid
sequenceDiagram
    autonumber
    participant VW as Voice worker
    participant API as Web /internal/v1
    participant TW as Twilio
    participant CT as Trusted contact

    VW->>API: GET /journeys/{id}/call-context (fresh: consent, status)
    API-->>VW: journey active, contact eligible
    alt journey not active or contact not eligible
        VW->>API: POST /journeys/{id}/events {escalation_skipped, reason}
    else proceed
        VW->>API: POST /journeys/{id}/escalate {reason missed_checkins or sos}
        API-->>VW: journey escalated, event written
        VW->>TW: SMS to contact: journey, ETA, last location only if authorised
        TW-->>VW: message sid
        VW->>API: POST /journeys/{id}/events {contact_sms_sent}
        opt escalation_preference = sms_then_call
            VW->>TW: calls.create to contact
            TW->>CT: ring
            CT-->>TW: answers
            VW->>CT: assistant reads the timeline
            VW->>API: POST /journeys/{id}/events {contact_called, result}
        end
    end
```

> **Changed on 27 Dec 2026:** the web app owns every text. `/escalate` and SOS queue the alert text there ([design](Emergency-Coordination-Technical-Design.md)). The voice service still sends its own text as drawn above, until section 6.5 of that design is built.

- Escalation writes are retried **aggressively and never dropped** (every few seconds, alerting if stuck) (proposed, from the project chat).
- `escalation_skipped` is a **(proposed)** event kind; the spec lists `escalated`, `contact_sms_sent`, `contact_called`.
- The SMS and the call never claim emergency services or a human have been dispatched (spec §9 rule 7). Location shows as unavailable when it is (rule 8).

### 5.9 Mid-call updates

A `journey.updated`, `checkins.rescheduled` or `journey.cancelled` event can arrive while a call is live. A consumer group hands the event to *any* worker, not necessarily the one holding the call, so routing is needed **(proposed)**: the receiving worker looks up `active_call:journey:{journey_id}`; if a call is live, it publishes the event on Redis pub/sub channel `ctl:{call_sid}`, which the holding worker subscribes to. This extends [`voice-service-layer-mermaid.md` §5](../diagrams/voice-service-layer-mermaid.md).

```mermaid
sequenceDiagram
    autonumber
    participant WEB as Web app domain
    participant OB as outbox_events
    participant RS as Redis Stream
    participant WA as Voice worker A (got event)
    participant WB as Voice worker B (holds call)
    participant RC as session:{call_sid}
    participant TW as Twilio

    WEB->>OB: journey.updated or journey.cancelled, same tx
    OB->>RS: relay XADD voice:checkins
    RS->>WA: XREADGROUP
    WA->>WA: GET active_call:journey:{id}
    alt no live call
        WA->>RS: XACK (next check-in will read fresh context)
    else call is live on worker B
        WA->>WB: PUBLISH ctl:{call_sid} event
        WA->>RS: XACK
        alt journey.cancelled
            WB->>TW: say goodbye, EndFrame, hang up
            WB->>WEB: POST outcome skipped, key call_sid + end
        else journey.updated
            WB->>WEB: GET call-context
            WB->>RC: HSET journey fields + version
            Note over WB,RC: agent uses the new ETA on its next turn
        end
    end
```

Changes the traveller makes *on* the call ("give me 20 more minutes") go the other way: the agent calls `POST /internal/v1/journeys/{id}/changes`, the web app applies them, writes the outbox row, and the resulting `journey.updated` comes back to the worker, which only refreshes if its cached `version` is older.

### 5.10 Write-back client

Every write to the web app goes through one client module **(proposed)**:

- Adds `Authorization: Bearer <INTERNAL_API_TOKEN>`.
- Adds `Idempotency-Key: <call_sid>:<action>` (for example `CA123:outcome:1`, `CA123:escalate`, `CA123:sms_sent`). The server stores the key and returns the first response on a repeat. This sits on top of the spec's `(id, attempt, status)` idempotency for outcomes.
- On network errors or `5xx`: exponential backoff with jitter, kept in a local Redis list `voice:writeback` so a worker restart doesn't lose it. Escalation and SOS writes retry every few seconds indefinitely and raise an alert after one minute.
- On `409` (version mismatch on `changes`): re-read `call-context`, refresh the cache, let the agent re-confirm with the traveller.
- On `404` or `410` (journey gone): drop and log.

```mermaid
flowchart LR
    ACT["action: outcome,<br/>escalate, event, changes"] --> KEY["Idempotency-Key =<br/>call_sid : action"]
    KEY --> SEND["POST /internal/v1/..."]
    SEND --> RES{"response"}
    RES -- "2xx" --> DONE(["done"])
    RES -- "409 version" --> REREAD["re-read call-context,<br/>refresh cache"]
    RES -- "5xx / timeout" --> Q["push to voice:writeback<br/>backoff + jitter"]
    Q --> SEND
    RES -- "404 / 410" --> LOG["drop + log"]
    Q -- "escalation stuck 60 s" --> ALERT["alert"]
```

### 5.11 Observability

- Langfuse through Pipecat OpenTelemetry: `PipelineTask(..., enable_tracing=True, enable_metrics=True)`, one trace per call, spans for STT, LLM, TTS with TTFB (stack §2.5).
- Trace attributes: `journey_id`, `call_sid`, `check_in_id`, `attempt`, `call_type` (`checkin`, `contact_alert`, later `inbound`), `stt_provider`, `tts_provider`, `language`. Internal UUIDs only; no phone numbers (spec §8.5).
- Metrics **(proposed)**: due-to-dial latency (`due_at` to `calls.create`), stream lag, sweeper finds (should be near zero; a rise means the stream is losing events), claim `409` rate, outcome mix, escalation time from first miss, write-back queue depth.

---

## 6. Shared contracts

These three must be agreed before either service writes code against the other.

### 6.1 Event schema (proposed)

Every message on `voice:sos` and `voice:checkins`:

| Field | Type | Notes |
|---|---|---|
| `event_id` | uuid | The `outbox_events.id`. Consumers dedupe on it |
| `type` | text | `checkin.due`, `journey.updated`, `journey.cancelled`, `checkins.rescheduled`, `sos.requested` |
| `journey_id` | uuid | |
| `check_in_id` | uuid null | Set for `checkin.due`; null for journey-level events |
| `version` | int | `journeys.version` after the change. Consumers ignore older versions |
| `occurred_at` | timestamptz | UTC |
| `attempt` | int | `checkin.due` only **(proposed addition)** |

Rules: the payload carries ids and the version, **not** journey details, so a stale event can never make the voice service act on old data; it always re-reads `call-context`. Add fields only; never rename or remove (consumers ignore unknown fields).

```mermaid
classDiagram
    class StreamEvent {
        uuid event_id
        string type
        uuid journey_id
        uuid check_in_id
        int version
        datetime occurred_at
        int attempt
    }
    class OutboxEvent {
        uuid id
        string topic
        json payload
        datetime created_at
        datetime delivered_at
    }
    class CheckIn {
        uuid id
        uuid journey_id
        int seq
        datetime due_at
        string status
        int attempt
        string claimed_by
        datetime lease_expires_at
        string call_sid
        json outcome_detail
    }
    OutboxEvent --> StreamEvent : relay XADD
    StreamEvent --> CheckIn : check_in_id
```

### 6.2 Internal API spec and token

From spec §7, with the proposed header added. Every request carries `Authorization: Bearer <token>`; writes also carry `Idempotency-Key` (proposed).

| Method | Path | Used by voice service for |
|---|---|---|
| `GET` | `/checkins/due?before=<ts>&limit=50` | Sweeper |
| `POST` | `/checkins/{id}/claim` `{worker_id, lease_sec}` | Orchestration step 2 |
| `POST` | `/checkins/{id}/started` `{call_sid}` | After `calls.create` |
| `POST` | `/checkins/{id}/outcome` `{status, attempt, call_sid, detail, occurred_at}` | Every attempt's result |
| `GET` | `/journeys/{id}/call-context` | Before dialling, mid-call refresh, before escalation |
| `POST` | `/journeys/{id}/changes` | In-call changes, `source="voice_call"` |
| `POST` | `/journeys/{id}/proposals/{pid}/apply` | Traveller confirmed on the call |
| `POST` | `/journeys/{id}/escalate` `{reason, detail}` | Escalation |
| `POST` | `/journeys/{id}/events` `{kind, provenance, summary, data}` | SMS sent, contact called, notes |
| `POST` | `/journeys/{id}/sos` | Voice SOS on a call |
| `GET` | `/outbox?after=<id>` | Spec's pull fallback; kept for replay **(see Q2)** |

The full call sequence across these endpoints:

```mermaid
sequenceDiagram
    autonumber
    participant V as Voice service
    participant I as /internal/v1
    participant D as app/domain
    participant P as Postgres

    V->>I: POST /checkins/{id}/claim, Bearer token
    I->>P: SELECT FOR UPDATE SKIP LOCKED, set claimed + lease
    I-->>V: 200 or 409
    V->>I: GET /journeys/{id}/call-context
    I->>P: read journey, user, contact, recent events
    I-->>V: context + version
    V->>I: POST /checkins/{id}/started {call_sid}, Idempotency-Key
    I->>P: status in_progress
    I-->>V: 200
    opt traveller changes the journey on the call
        V->>I: POST /journeys/{id}/changes, source voice_call, base_version
        I->>D: propose_changes()
        D->>P: apply now-parts, hold proposal, event, version + 1, outbox
        I-->>V: applied_now + proposal
        V->>I: POST /proposals/{pid}/apply after spoken yes
        I->>D: apply_proposal()
    end
    V->>I: POST /checkins/{id}/outcome {status, attempt}, Idempotency-Key
    I->>D: record outcome
    D->>P: check_ins row + journey_events, actor calling_service
    I-->>V: 200 (repeat returns the same 200)
    opt retries used up or help requested
        V->>I: GET call-context (fresh consent + status)
        V->>I: POST /journeys/{id}/escalate {reason}
        I->>D: escalate(), only path to escalated
        D->>P: status escalated, event, version + 1, outbox
        V->>I: POST /journeys/{id}/events {contact_sms_sent}
        V->>I: POST /journeys/{id}/events {contact_called}
    end
```

Token handling: `INTERNAL_API_TOKENS` holds two tokens so one can be rotated while the other still works (spec §7). The voice service reads its token from its own env var, e.g. `INTERNAL_API_TOKEN` **(proposed name)**. `/internal/v1` is not exposed via CORS and should be reachable only from the voice service (Render private network, **proposed**).

### 6.3 Outcome status values

From spec §4.1. They must stay distinct: never merge `no_answer`, `unreachable`, `failed` and `uncertain`, and none of them alone proves danger (spec §9 rule 6).

| Status | Set by | Meaning | Twilio signal (proposed mapping) | Next step |
|---|---|---|---|---|
| `pending` | web | waiting for `due_at` | | |
| `claimed` | web, on claim | a worker holds the lease | | |
| `in_progress` | web, on `started` | call placed | | |
| `confirmed_safe` | voice | traveller said they're fine | `completed`, AnsweredBy `human` | wait for next check-in |
| `help_requested` | voice | traveller asked for help | `completed`, human, intent help | escalate now, no retries |
| `no_answer` | voice | rang out, busy, or voicemail | `no-answer`, `busy`, AnsweredBy `machine_*` | retry or escalate |
| `unreachable` | voice | number can't be reached | `failed` with unreachable error codes | retry or escalate |
| `failed` | voice | our side or carrier failed | `failed` (other) | retry or escalate |
| `uncertain` | voice | answered but no clear answer | `completed`, human, no clear intent | retry or escalate |
| `skipped` | web (complete/cancel), voice (mid-call cancel) | not needed any more | | stop |
| `superseded` | web, on recompute | replaced by a newer row | | stop |

The raw Twilio status, `AnsweredBy`, error code and a transcript snippet go in `outcome_detail` (spec §4.1).

---

## 7. Ownership matrix

| Capability | Owner | Who may read | Who may write |
|---|---|---|---|
| Users, auth sessions, profile | Web app | Web app; voice via `call-context` (name, language only) | Web app |
| Emergency contacts | Web app | Web app; voice via `call-context` | Web app |
| Consent status (iter 4) | Web app | Voice via `call-context`, re-read at escalation | Web app |
| Journeys and state machine | Web app | Web app; voice via `call-context` | Web app only. Voice requests changes via `/internal/v1` |
| `journeys.status = escalated` | Web app (records) / voice (decides) | Both | Web app, only when voice calls `/escalate` |
| Journey event log | Web app | Web app, dashboard; voice via `call-context` (recent events) | Web app; voice appends via `/events` |
| Check-in schedule (`check_ins` rows) | Web app | Web app; voice via `/checkins/due`, `call-context` | Web app; voice changes status via claim, started, outcome |
| Retry timing | Voice | Voice | Voice (Redis `voice:retries`, proposed) |
| `outbox_events` | Web app | Web app relay | Web app (same transaction as the change) |
| Redis Streams `voice:sos`, `voice:checkins` | Web app produces / voice consumes | Voice | Web app relay (XADD); voice (XACK) |
| Session cache `session:{call_sid}` | Voice | Voice | Voice |
| Concurrency locks and semaphores | Voice | Voice | Voice |
| Twilio calls and their webhooks | Voice | Voice | Voice |
| Twilio texts and their webhook | Web app | Web app; voice via `call-context` (`alert`) | Web app (`sms_messages`) |
| Call audio pipeline and in-call agent | Voice | Voice | Voice |
| Browser voice agent (`/ws/voice`) | Web app | Web app | Web app |
| Dashboard REST + SSE | Web app | Frontend | Web app |
| Postgres schema and migrations | Web app | Web app; voice read-only role at most (see Q1) | Web app |
| Internal API contract (`INTERNAL_API.md`) | Web app (publishes) | Both | Web app, changes agreed with voice |
| Event schema | Shared | Both | Additive changes only, agreed by both |
| Langfuse traces | Each service for its own sessions | Owner | Each service |

---

## 8. Open questions

| # | Question | Current leaning | Decide by |
|---|---|---|---|
| Q1 | Does the voice service get a read-only DB role at all, or API only? | API only to start; add a read-only role on a few views only if `call-context` latency hurts | Before iteration 3 coding |
| Q2 | Queue vs polling: keep Redis Streams + sweeper, or go back to the spec's polling + `GET /outbox`? Keep `GET /outbox` for replay? | Hybrid; revisit once all layers are discussed (project chat) | After layer review |
| Q3 | Agent layer: Pipecat Flows or LangGraph? | **Decided: LangGraph** (§5.7) | Done |
| Q4 | Ticker precision for `checkin.due`: 30 s tick vs shorter tick, or publish ahead with a `due_at` and let the worker wait? | Start with 30 s; measure due-to-dial latency | After first real calls |
| Q5 | How do retries survive a voice-service crash? Should `/checkins/due` also return rows with a missed outcome, `attempt < retry_attempts` and `outcome_at + retry_gap_min <= now`? | Yes, so the sweeper is the safety net for retries too | Before M5-style tests for iteration 3 |
| Q6 | Lease vs call length: the spec returns an expired lease to `pending`. Does that apply to `in_progress` rows? A long call must not be re-claimed. | Lease applies only to `claimed`; `in_progress` is never returned by `/checkins/due`; add a stuck-call timeout (e.g. 15 min) that marks `failed` | Internal API review |
| Q7 | Mid-call routing: pub/sub `ctl:{call_sid}` (proposed here) vs one consumer per call vs pinning a journey to a worker? | Pub/sub; simplest with a consumer group | Voice service design |
| Q8 | What does `sos.requested` from the app trigger: call the traveller first, or go straight to the contact? | Straight to escalation (SMS, then call), plus show 112 guidance in the app | Safety review |
| Q9 | Escalation when the contact isn't eligible (iter 4 consent declined) or doesn't answer: try the next contact by `priority`? | Next eligible contact by priority, and record `escalation_skipped` events | Iteration 4 |
| Q10 | Should outcome idempotency use the new `Idempotency-Key` header, the spec's `(id, attempt, status)`, or both? | Both; header for all writes, tuple stays as the DB constraint | Internal API review |
| Q11 | Redis hosting and persistence (Render Key Value, Upstash, AOF on/off)? | Managed Redis with AOF; the sweeper covers loss anyway | Deployment |
| Q12 | Transcript retention: how long in Redis, `outcome_detail` and Langfuse, given they hold personal safety data? | 15 min in Redis; snippet only in `outcome_detail`; Langfuse retention to be set | Privacy review |
| Q13 | Human transfer: when does the bot hand the traveller to a person, and to whom? | Iteration 4; `auto_hang_up=False` + `<Dial>` or `<Conference>` | Iteration 4 |

---

## 9. Diagram index

| Diagram | Where |
|---|---|
| System context | §1 |
| Responsibility map | §2 |
| End-to-end check-in call (sequence) | §3 |
| Journey state machine | §4.2 |
| Check-in schedule recompute | §4.3 |
| Outbox and relay | §4.4 |
| Trigger consumer loop | §5.1 |
| Call lifecycle, retries and escalation (state) | §5.3 |
| Session cache | §5.4 |
| Audio pipeline | §5.5 |
| Escalation execution (sequence) | §5.8 |
| Mid-call updates (sequence) | §5.9 |
| Write-back client | §5.10 |
| Event schema (class) | §6.1 |
| Internal API (sequence) | §6.2 |
| Concurrency and rate limits | [`voice-service-layer-mermaid.md` §6](../diagrams/voice-service-layer-mermaid.md) |
| Queue vs polling, plain words | [`voice-service-layer-mermaid.md` §3](../diagrams/voice-service-layer-mermaid.md) |
| Whole product story (Excalidraw) | [`nightshift-process-flow.png`](../diagrams/nightshift-process-flow.png), explained in [`nightshift-process-flow.md`](../diagrams/nightshift-process-flow.md) |

**Note on the earlier diagram:** [`voice-service-layer-mermaid.md` §1](../diagrams/voice-service-layer-mermaid.md) draws the outbox relay and the `checkin.due` scheduler inside the voice service box. This doc places both in the **web app** (they read `outbox_events` and `check_ins`, which the voice service must not write). That diagram should be updated to match.
