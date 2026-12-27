# NightShift: Web App Service Technical Responsibilities

**Version:** v1, 20 Dec 2026
**Owner:** shivansh
**Status:** Draft. Everything already in the build spec, the tech stack doc or the microservice split doc is cited. Anything new in this doc is tagged **(proposed)**.
**Scope:** the **web app service only**: the FastAPI backend in `web-service/`, its worker, its Postgres schema and the Next.js frontend in `web/`. The voice service (phone calls, Twilio, the in-call agent) is covered in `NightShift-Microservice-Split.md` §5 and is only mentioned here where the two meet.
**Related docs:** `NightShift-WebApp-Build-Spec.md` (cited as "spec §n"), `NightShift-Tech-Stack.md` ("stack §n"), `NightShift-Microservice-Split.md` ("split §n"), `Backend-Status-Audit.md` ("audit §n"), `DECISIONS.md`, `INTERNAL_API.md`, `NightShift-Product-Ideation.md` ("ideation §n").

> **How to use this file:** §1 gives the shape of the service and one table with the status of every area. §2 to §16 take one responsibility area each, always in the same order: **what it does**, **key rules**, **interfaces**, **status** and **what's left**. §17 is the combined backlog in priority order. Status comes from the audit of commit `2026f5f` (20 Dec 2026, 77 tests passing).

**Status legend:** ✅ done · 🟡 partial · ❌ missing · ⚪ intentionally different from the spec (recorded in `DECISIONS.md`) · 🔮 later iteration by design

---

## 0. The one-paragraph summary

The web app service is NightShift's **source of truth**. It owns users, sessions, profiles, emergency contacts and (from iteration 4) their consent, every journey and its state machine, the check-in schedule, the append-only event log, every safety rule and the database itself. It serves the traveller through a public REST API, a per-user SSE stream and a browser voice agent that can only fill drafts. It serves the voice service through a service-authenticated internal API and a transactional outbox. Every rule lives in one domain layer (`app/domain`), and every surface (form, browser voice, phone call) calls the same functions. Almost all of the iteration 2 build is done; what's left is mostly the plumbing the voice service needs (the `checkin.due` trigger, the Redis relay, a shared event schema, idempotency keys, a crash-safe retry path) plus migrations and a handful of correctness fixes.

---

## 1. Service at a glance

### 1.1 Inside the service

```mermaid
flowchart TB
    subgraph CLIENTS["Callers"]
        BR(["Browser<br/>Next.js on Vercel"])
        VS(["Voice service<br/>separate Render service"])
    end

    subgraph WEB["Web app service: FastAPI on Render"]
        direction TB
        REST["/api/v1 public REST<br/>cookies + CSRF"]
        SSE["/api/v1/journeys/stream<br/>SSE, one per user"]
        WSV["/ws/voice<br/>Pipecat browser agent"]
        INT["/internal/v1<br/>service bearer token"]
        DOM["app/domain<br/>users, contacts, journeys,<br/>changes, schedule, checkins, events"]
        WRK["Worker, 30 s tick<br/>advisory lock"]
        REST --> DOM
        WSV --> DOM
        INT --> DOM
        WRK --> DOM
    end

    PG[("Postgres on Neon<br/>owned by the web app")]
    REDIS[("Redis Streams<br/>voice:sos, voice:checkins<br/>(proposed)")]
    LF["Langfuse"]
    AI["OpenAI gpt-6-luna,<br/>STT and TTS providers"]

    BR -- "REST via Next rewrite" --> REST
    BR -- "EventSource" --> SSE
    BR -- "WebSocket, protobuf,<br/>one-time token" --> WSV
    VS -- "Bearer token" --> INT
    DOM --> PG
    SSE --> PG
    WRK -. "relay XADD (proposed)" .-> REDIS
    REDIS -. "XREADGROUP" .-> VS
    WSV --> AI
    WSV --> LF
```

The rule of thumb from split §2 holds here: **if it decides what a journey is, it belongs to the web app.** Route handlers, Pipecat tools and internal routes are thin; they parse, authenticate, scope to a user and call `app/domain` (spec §0 rule 2).

### 1.2 Status of every area

| § | Area | Status | Biggest gap |
|---|---|---|---|
| 2 | Auth and users | ✅ | Refresh-token reuse detection; rate limit is per instance |
| 3 | Profile, defaults and trusted contacts | ✅ | None blocking |
| 4 | Consent lifecycle | 🔮 hook only | Whole iteration 4 flow |
| 5 | Journey domain layer and state machine | ✅ | SOS status check, idempotent escalate |
| 6 | Change proposals and versioning | ✅ | `If-Match` on four endpoints |
| 7 | Check-in schedule generation and recompute | ✅ | None blocking |
| 8 | Scheduler and outbox | 🟡 | `checkin.due`, Redis relay, event schema |
| 9 | Internal API `/internal/v1` | 🟡 | `Idempotency-Key`, retry path, stuck-call timeout |
| 10 | Web voice agent and tools | ✅ | Smart turn detection not wired |
| 11 | Dashboard REST and SSE | ✅ ⚪ | Stream misses claim/started; polling cost |
| 12 | SOS handling | 🟡 | No journey status check; no version on the event |
| 13 | Data model | 🟡 | `idempotency_keys` table, outbox dedupe columns |
| 14 | Security | 🟡 | Private network for `/internal/v1` |
| 15 | Observability | ✅ | No service metrics or structured logs yet |
| 16 | Migrations and deployment | ❌ ⚪ | No migration tool; no deploy config |

---

## 2. Auth and users

### What it does
Owns sign-up, sign-in, sign-out, session refresh and the `me` endpoint, all first-party in FastAPI (spec §2.1). Issues the one-time token that lets a browser open the voice websocket (§10).

### Key rules
- Passwords hashed with **Argon2id** (`pwdlib`). A sign-in for an unknown email still runs a dummy hash so timing doesn't reveal which emails exist.
- **Access token:** HS256 JWT, 15 minutes. **Refresh token:** random, 30 days, stored only as a hash in `auth_sessions`, **rotated on every refresh**.
- Both tokens live in `HttpOnly`, `SameSite=Lax` cookies, `Secure` everywhere except `APP_ENV=local`.
- **CSRF double submit:** every cookie-authenticated write must send `X-CSRF-Token` matching the `ns_csrf` cookie.
- **Rate limits:** sign-in per IP and per email, sign-up per IP (`AUTH_RATE_LIMIT_PER_MIN`, default 10).
- Emails are lower-cased on the way in (⚪ no `citext`).
- Outside `local`, startup refuses the default `JWT_SECRET` and the dev internal tokens (`config.py` validator).
- Phone is stored in E.164 and verified with a code by SMS (`/me/phone/code`, `/me/phone/verify`). It must be SMS, since Twilio India doesn't allow voice OTP (spec §2.1).

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant N as Next.js rewrite
    participant A as FastAPI auth
    participant P as Postgres

    B->>N: POST /api/v1/auth/sign-in {email, password}
    N->>A: same request, first-party cookies
    A->>A: rate limit per IP and email
    A->>P: load user, verify Argon2id (dummy hash on miss)
    A->>P: insert auth_sessions with refresh_token_hash
    A-->>B: Set-Cookie access JWT 15 min, refresh 30 d, ns_csrf
    Note over B,A: later, any write
    B->>A: PATCH /me/profile with X-CSRF-Token header
    A->>A: header must equal ns_csrf cookie
    Note over B,A: access token expired
    B->>A: POST /auth/refresh
    A->>P: match hash, revoke old row, insert new row
    A-->>B: new access and refresh cookies
```

### Interfaces
| Method | Path | Notes |
|---|---|---|
| `POST` | `/api/v1/auth/sign-up` | `{email, password, display_name}`, 201 with profile |
| `POST` | `/api/v1/auth/sign-in` | sets cookies |
| `POST` | `/api/v1/auth/refresh` | rotates refresh token |
| `POST` | `/api/v1/auth/sign-out` | revokes the session, clears cookies |
| `GET` | `/api/v1/auth/me` | current profile |

Code: `app/auth.py` (`current_user`, `start_session`, token and CSRF helpers), `app/api/account.py`. Frontend: `app/(auth)/sign-in`, `sign-up`, `components/AuthForm.tsx`, `proxy.ts` redirects protected pages.

### Status (audit §3.6)
| Item | Status |
|---|---|
| Argon2id, constant-time miss | ✅ |
| 15 min JWT, 30 day rotating hashed refresh token | ✅ |
| Cookie flags, CSRF double submit | ✅ |
| Rate limits | 🟡 in memory, per instance |
| Default secrets refused outside local | ✅ |
| `AuthProvider` interface | ⚪ not built; `app/auth.py` is the swap point |
| Refresh-token reuse detection | ❌ (not in spec) |

### What's left
1. **Refresh-token reuse detection (proposed):** if a revoked refresh token is presented again, revoke every session in that chain and force a sign-in. Today an old stolen token simply fails, but the thief's newer token keeps working.
2. Move the rate limit to Postgres or Redis before running more than one instance.

---

## 3. Profile, defaults and trusted contacts

### What it does
Stores the traveller's profile, their default journey preferences, and their emergency contacts, which can be reused across journeys (spec §1, M1, M2).

### Key rules
- **Profile:** `display_name`, `phone_e164` (validated with `phonenumbers`), IANA `timezone` (auto-detected in the browser), `preferred_language` (`en` or `hi` only, ⚪ because those are the languages the voice stack speaks), `location_sharing_default`, `notification_channels`, `escalation_preference`.
- **Defaults** (`journey_defaults`, one row per user): interval 15, count 3, retries 2, retry gap 3, default contact, share location. Defaults are **copied onto a journey at creation and never read again** (spec §9 rule 2).
- **Scheduled check-ins and retries are separate fields everywhere** (spec §9 rule 1).
- **Contacts:** name, E.164 phone unique per user among live rows, relationship, aliases (spoken names such as "didi", used by voice matching), language, priority.
- **Soft delete only.** Historical journeys keep pointing at a deleted contact.
- **Delete protection:** deleting a contact that is the escalation contact of a `scheduled` or `active` journey returns `409` unless `?reassign_to=<id>` names an eligible replacement.
- Every query is scoped by `user_id`; another user's contact returns `404` (spec §9 rule 9).

### Interfaces
| Method | Path |
|---|---|
| `GET` / `PATCH` | `/api/v1/me/profile` |
| `GET` / `PUT` | `/api/v1/me/journey-defaults` |
| `GET` / `POST` | `/api/v1/contacts` |
| `PATCH` | `/api/v1/contacts/{id}` |
| `DELETE` | `/api/v1/contacts/{id}?reassign_to=` |

Domain: `app/domain/users.py`, `app/domain/contacts.py` (`resolve_contact_ref` for voice, `is_escalation_eligible`), `journeys.remove_contact`. Frontend: `app/(app)/settings`, `app/(app)/contacts`.

### Status
✅ All of the above (audit §3.1, §3.3, §3.5). Cross-user isolation and phone validation are tested.

### What's left
Nothing blocking. Contact `priority` is stored but nothing uses it yet; it becomes the escalation order in iteration 4 (split Q9).

---

## 4. Consent lifecycle (iteration 4)

### What it does
Makes sure a nominated contact **knowingly accepts** before NightShift calls them, messages them or shares anything with them (ideation §5). TRAI also requires the recipient's consent for the purpose (stack §2.4). The web app owns the whole lifecycle; the voice service only reads `consent_status` through `call-context` and re-reads it at escalation time (split §4.1, §5.4).

### Key rules
- **One gate:** `is_escalation_eligible(contact)` in `app/domain/contacts.py` is the only place eligibility is decided (spec §9 rule 3). It is used when choosing a contact, confirming a journey, restoring a contact by undo, and building `call-context`.
- Today it returns `True` when `consent_status` is `NULL` **or** `accepted`, and the contact isn't deleted. Iteration 4 changes it to `accepted` only, and nothing else has to change.
- Statuses (ideation §5.1): `pending`, `accepted`, `declined`, `expired`, `revoked`, `suspended`. They already exist as a Postgres enum; the column is `NULL` for every contact in this build.
- Acceptance is an explicit action, never a side effect of opening the link. Pending or declined contacts never see journey or location data (ideation §5.4).
- Accepting is not blanket permission: notifications, journey information, location, conversational assistance and assistance requests are separate permissions (ideation §5.3).

```mermaid
stateDiagram-v2
    [*] --> unset: contact added (this build)
    unset --> pending: invite sent by SMS (proposed)
    pending --> accepted: contact taps Accept
    pending --> declined: contact taps Decline
    pending --> expired: link validity ends
    expired --> pending: traveller re-invites
    declined --> pending: traveller re-invites
    accepted --> revoked: either side withdraws
    accepted --> suspended: phone changed or re-verify needed
    suspended --> pending: re-verification invite
    revoked --> pending: new invite
    note right of accepted
        only state where
        is_escalation_eligible is true
        from iteration 4
    end note
```

### Interfaces
> **Built in `web-service` on 27 Dec 2026,** following [`Emergency-Coordination-Technical-Design.md`](Emergency-Coordination-Technical-Design.md) §3 and §5, which replaces the proposal below. The main differences: the web app sends the texts itself, links are signed and never stored, tokens travel in the request body, and accepting needs a code sent to the contact's phone.

The original proposal:

| Piece | Proposal |
|---|---|
| Table `contact_invitations` | `id`, `contact_id`, `token_hash`, `expires_at` (e.g. 7 days), `sent_at`, `responded_at`, `response`, `permissions` jsonb, `terms_version` |
| `POST /api/v1/contacts/{id}/invite` | Traveller sends or re-sends; writes an outbox row `contact.invite_requested` so the voice service (which owns Twilio) sends the SMS |
| `GET /api/v1/invites/{token}` | Public, unauthenticated page data: who invited them, what accepting means |
| `POST /api/v1/invites/{token}/accept` and `/decline` | Explicit action; sets `consent_status`, `consent_updated_at`; one-time token |
| `POST /api/v1/invites/{token}/revoke` | Contact withdraws later |
| Event | `contact_consent_changed` on every open journey that uses the contact, so the timeline shows it |
| Rule on revoke mid-journey | Open journeys using that contact show a banner and block confirm of new ones; existing active journeys keep monitoring but escalation falls to the next eligible contact by `priority` (split Q9) |

### Status
✅ Backend, `/invite`, `/alert` and the contacts screen. `CONSENT_REQUIRED` is still off, so the gate accepts `NULL`; turn it on when no journey is open.

### What's left
"Material changes need renewed consent": `terms_version` is saved but nothing asks again yet (ideation §5.4).

---

## 5. Journey domain layer and state machine

### What it does
The single home for journey rules: create, update, discard, confirm, cancel, complete, escalate, SOS, and every status transition (spec §0 rule 2, §5.2). REST routes, browser voice tools and internal routes all call it.

### Key rules
- **One domain layer.** No journey rule in a route handler or a Pipecat tool. Changes live in `changes.py` next to `journeys.py` (⚪ split only for file size).
- **Text and voice create the same journey.** Voice only fills a `draft` through the same functions as the form. The traveller confirms on screen (spec §0 rule 3).
- **Every transition** writes a `journey_events` row, bumps `version` and (where relevant) writes an `outbox_events` row, **in the same transaction** (`events.touch` + `events.record` + `events.outbox`).
- **One active journey per user**, enforced in code (`_ensure_no_active`) and by a partial unique index. A second confirm returns `409`. A scheduled journey that comes due while another is active stays scheduled (DECISIONS).
- **Confirm** validates the draft, requires an eligible escalation contact, copies per-journey settings, generates check-ins, and goes straight to `active` if `start_at <= now`.
- **Only the voice service can escalate**, and only through `/internal/v1/journeys/{id}/escalate` (spec §9 rule 6). A missed call, a route change or a still phone is never proof of danger.
- The traveller can still complete or cancel an escalated journey; the log keeps the escalation.
- Drafts expire after 30 minutes (worker).
- `missing_fields(draft, defaults)`, `defaults_applied` and `checkin_preview` come back with every draft, so neither the form nor the voice agent computes anything itself.

```mermaid
stateDiagram-v2
    [*] --> draft: form or browser voice
    draft --> scheduled: confirm, start_at in future
    draft --> active: confirm, start_at now or past
    draft --> [*]: discard or 30 min expiry
    scheduled --> active: worker, start_at reached
    scheduled --> cancelled: cancel
    active --> completed: I am home, confirmed
    active --> cancelled: cancel
    active --> escalated: internal escalate only
    escalated --> completed: traveller completes
    escalated --> cancelled: traveller cancels
    completed --> [*]
    cancelled --> [*]
```

### Interfaces (domain)
```python
create_draft(user, draft: JourneyDraft, via) -> Journey
update_draft(user, journey_id, patch: JourneyDraft, base_version) -> Journey
discard_draft(user, journey_id)
confirm_journey(user, journey_id, base_version) -> Journey
cancel_journey(user, journey_id, reason) -> Journey
complete_journey(user, journey_id, actor) -> Journey
escalate(journey_id, reason, detail) -> Journey          # internal API only
request_sos(user, journey_id, note, actor) -> SosResult   # see §12
remove_contact(user, contact_id, reassign_to) -> None
```
Required to confirm: origin, destination, one of duration or arrival, interval (5 to 120), count (1 to 12), retries (0 to 5) and an eligible escalation contact (spec §5.1).

### Status (audit §3.3)
| Item | Status |
|---|---|
| All operations, every state-machine edge (tested) | ✅ |
| Version and event in the same transaction | ✅ |
| One active journey (code + index) | ✅ |
| `missing_fields`, `defaults_applied`, preview | ✅ |
| Escalate only via internal API | ✅ |
| Escalate idempotent on repeat | 🟡 second call returns `409` |
| SOS restricted to open journeys | 🟡 see §12 |

### What's left
1. **Idempotent `escalate` (P1):** a repeat on an already escalated journey with the same reason returns `200` and the journey, not `409`. A retrying voice service must not see an error.
2. A test for the concurrent-confirm race (today only the DB index covers it).

---

## 6. Change proposals and versioning

### What it does
Applies mid-journey changes ("give me 20 more minutes", "change my destination", "if I don't answer, call my sister") from the form, the browser voice agent and the phone call through one function, with a confirmation policy and undo (spec §5.3).

### Key rules
- **A change set is a list**, because one sentence can hold several changes. Types: `extend_eta`, `set_arrival`, `change_destination`, `set_escalation_contact`, `report_route_change`, `report_travel_mode`, `pause_checkins`, `set_checkin_interval`, `complete_journey`, `cancel_journey`. (⚪ no `share_location` change type.)
- **Confirmation policy** (`nlu_types.APPLY_IMMEDIATELY`):

| Change type | Needs explicit confirmation? |
|---|---|
| `extend_eta`, `set_arrival`, `report_route_change`, `report_travel_mode` | No. Apply now, read back, still undoable |
| `change_destination`, `pause_checkins`, `set_checkin_interval` | Yes |
| `set_escalation_contact` | Yes, always |
| `complete_journey`, `cancel_journey` | Yes |

- **Mixed sets split:** the no-confirm parts apply now; the rest become one proposal. Proposals expire after 5 minutes.
- A route change or travel-mode change is recorded as `user_reported`. It never ends the journey and never starts a new one.
- **Everything changes the same journey.** Nothing silently creates a new one (spec §9 rule 4).
- **Undo:** `revert_last_change` restores the most recent applied change from its `before` snapshot (an extra column on `journey_changes`), writes `change_reverted`, and recomputes check-ins. A restored contact must still pass `is_escalation_eligible`.
- **Optimistic concurrency:** every change bumps `journeys.version`. Mutating calls send `If-Match: <version>` or `base_version`. A mismatch returns `409` with the current journey in the body, so the caller (or the voice agent) re-reads and re-confirms.
- `source` is `form`, `voice_web` or `voice_call`. Changes through the internal API are logged with `actor=traveller_voice_call`, because the traveller said them (DECISIONS).

```mermaid
flowchart TB
    IN["JourneyChangeSet<br/>from form, browser voice or phone"] --> VER{"base_version<br/>matches?"}
    VER -- "no" --> C409["409 with current journey"]
    VER -- "yes" --> SPLIT["split by confirmation policy"]
    SPLIT --> NOW["no-confirm parts<br/>extend_eta, set_arrival,<br/>route or mode report"]
    SPLIT --> HOLD["confirm parts<br/>destination, pause, interval,<br/>contact, complete, cancel"]
    NOW --> APPLY["apply now:<br/>event, version + 1,<br/>recompute check-ins, outbox"]
    HOLD --> PROP["journey_changes row<br/>status proposed, 5 min TTL"]
    PROP --> DEC{"traveller decides"}
    DEC -- "apply" --> APPLY2["apply_proposal:<br/>event, version + 1, outbox"]
    DEC -- "reject" --> REJ["rejected"]
    DEC -- "no answer 5 min" --> EXP["expired by worker"]
    APPLY & APPLY2 --> UNDO["revert_last_change<br/>restores before snapshot"]
```

### Interfaces
| Method | Path | Notes |
|---|---|---|
| `POST` | `/api/v1/journeys/{id}/changes` | `JourneyChangeSet` → `{applied_now, proposal, journey}` |
| `POST` | `/api/v1/journeys/{id}/proposals/{pid}/apply` | |
| `POST` | `/api/v1/journeys/{id}/proposals/{pid}/reject` | |
| `POST` | `/api/v1/journeys/{id}/revert-last-change` | |
| `POST` | `/internal/v1/journeys/{id}/changes`, `/proposals/{pid}/apply` | same functions, `source=voice_call` |

Domain: `propose_changes`, `apply_proposal`, `reject_proposal`, `revert_last_change`, `expire_proposals` in `app/domain/changes.py`.

### Status
✅ Policy, mixed sets, revert, 409 and expiry are all tested (audit §3.3).
🟡 `If-Match` / `base_version` is accepted on draft patch, confirm and changes, but **not** on cancel, complete, revert or proposal apply (audit §3.5; spec §6 says all mutating journey endpoints).

### What's left
1. Accept `If-Match` on cancel, complete, revert and apply (P2, low risk).
2. Decide whether `share_location` gets a change type (it needs "always confirm" per spec §5.3).

---

## 7. Check-in schedule generation and recompute

### What it does
Turns a journey's interval, count and arrival time into `check_ins` rows, and keeps them right when the journey changes (spec §4.3). The voice service consumes these rows; it never creates them.

### Key rules
- **On confirm** (`plan_initial`): `due_at[i] = start_at + i * interval` for `i = 1..count`, capped so none is later than `expected_arrival_at + interval`.
- **On ETA or interval change** (`recompute`): keep resolved, in-flight and overdue rows; mark future `pending` rows `superseded`; regenerate the remaining count over the new window. ⚪ The cadence restarts from now, not the old grid.
- **Pause N minutes** (`pause`): supersede `pending` rows inside the window and put **one** row at the window end. The window must end by `expected_arrival_at + 60 min`, so a pause can't quietly switch monitoring off.
- **Complete or cancel** (`skip_remaining`): `pending` and `claimed` rows become `skipped`.
- **Late start:** a journey started late by the worker restarts its cadence from the actual start.
- **Retries are not rows.** A retry is the same check-in with `attempt + 1`; the voice service owns retry timing using `retry_attempts` and `retry_gap_min` from the journey.
- Every schedule change writes `checkins.rescheduled` to the outbox, including undo.
- The eleven check-in statuses stay distinct. Never merge `no_answer`, `unreachable`, `failed` and `uncertain` (spec §4.1).

```mermaid
flowchart LR
    C1["confirm_journey"] --> GEN["plan_initial<br/>seq 1..count, pending"]
    X1["extend_eta, set_arrival,<br/>set_checkin_interval"] --> SUP["future pending rows<br/>superseded"]
    SUP --> REGEN["regenerate remaining<br/>count from now"]
    P1["pause_checkins N"] --> MOVE["rows in window superseded,<br/>one row at window end"]
    E1["complete or cancel"] --> SKIP["pending and claimed<br/>become skipped"]
    GEN & REGEN & MOVE & SKIP --> TXN["same transaction:<br/>event, version + 1,<br/>checkins.rescheduled outbox"]
```

Check-in row lifecycle, with what is built and what is proposed:

```mermaid
stateDiagram-v2
    state "failed, call stuck" as failed_stuck
    [*] --> pending: plan_initial or recompute
    pending --> claimed: POST claim, lease
    claimed --> pending: lease expires (worker)
    claimed --> in_progress: POST started
    in_progress --> confirmed_safe: outcome
    in_progress --> help_requested: outcome
    in_progress --> missed: outcome no_answer, unreachable, failed, uncertain
    missed --> claimed: retry claim, attempt + 1 (proposed)
    in_progress --> failed_stuck: no outcome after 15 min (proposed)
    pending --> superseded: recompute or pause
    pending --> skipped: complete or cancel
    claimed --> skipped: complete or cancel
    confirmed_safe --> [*]
    help_requested --> [*]
    superseded --> [*]
    skipped --> [*]
    note right of missed
        stands for the four
        distinct statuses
    end note
```

### Interfaces
Pure functions in `app/domain/schedule.py`: `plan_initial`, `recompute`, `pause`, `skip_remaining`. Called only from `journeys.py`, `changes.py` and the worker.

### Status
✅ All rules, tested in `test_rules.py` and the M3 acceptance test (audit §3.4).

### What's left
Nothing in the schedule itself. The retry and stuck-call arrows above belong to the internal API (§9).

---

## 8. Scheduler and outbox

### What it does
Runs the service's periodic work and tells the voice service, reliably, that something happened. Two halves: the **worker tick** (spec §4.2, §13) and the **transactional outbox** with its relay to Redis Streams (split §4.4).

### Key rules
- **Worker tick, every 30 s**, under `pg_try_advisory_xact_lock`, so only one instance runs it even with several app instances (`RUN_WORKER=true` runs it in-process). No in-memory timers. Each tick:
  1. moves `scheduled` → `active` when `start_at` passes (late starts restart the cadence);
  2. expires drafts (30 min) and proposals (5 min);
  3. returns expired `claimed` leases to `pending`;
  4. **(proposed)** writes `checkin.due` for due check-ins (below);
  5. **(proposed)** marks `in_progress` rows with no outcome after 15 minutes as `failed` (split Q6).
- **Outbox rows are written in the same transaction as the change**, never after it. Topics today: `journey.updated`, `journey.cancelled`, `checkins.rescheduled`, `sos.requested`.
- **`checkin.due` (proposed, split §4.4):** `pending` check-ins on `active` journeys with `due_at <= now` get one outbox row per `(check_in_id, attempt)`. A unique index on that pair stops duplicates when ticks overlap. Retry-eligible rows (§9) get a `checkin.due` with the next attempt.
- **Relay (proposed):** read undelivered rows (`delivered_at IS NULL`, oldest first, `FOR UPDATE SKIP LOCKED`), `XADD` to Redis, then set `delivered_at`. `sos.requested` goes to `voice:sos`; everything else to `voice:checkins`. If Redis is down, rows wait in Postgres and nothing is lost.
- **Payloads carry ids and the version, not journey details** (split §6.1), so a stale event can never make the voice service act on old data; it always re-reads `call-context`. Fields are only ever added.
- **Precision:** a 30 s tick means a call can start up to 30 s late. Fine for 15-minute intervals; measure due-to-dial latency before tightening (split Q4).

```mermaid
flowchart TB
    subgraph TX["One Postgres transaction"]
        CH["domain change"] --> EV["journey_events row"] --> VER["version + 1"] --> OBX["outbox_events row"]
    end

    subgraph TICK["Worker every 30 s, advisory lock"]
        T1["scheduled to active"]
        T2["expire drafts and proposals"]
        T3["release expired claimed leases"]
        T4["checkin.due rows,<br/>unique check_in_id + attempt<br/>(proposed)"]
        T5["in_progress over 15 min<br/>to failed (proposed)"]
    end
    T4 --> OBX

    RELAY["Relay loop (proposed)<br/>undelivered rows,<br/>FOR UPDATE SKIP LOCKED"]
    OBX -.-> RELAY
    RELAY --> Q{"topic"}
    Q -- "sos.requested" --> S1[["XADD voice:sos"]]
    Q -- "everything else" --> S2[["XADD voice:checkins"]]
    S1 & S2 --> MARK["set delivered_at"]
    RELAY -- "Redis down" --> HOLD["rows stay, retry next loop"]
```

### Interfaces
**Stream event (split §6.1, proposed, must be agreed with the voice service before either side codes against it):**

| Field | Type | Notes |
|---|---|---|
| `event_id` | uuid or bigint | `outbox_events.id`; consumers dedupe on it |
| `type` | text | `checkin.due`, `journey.updated`, `journey.cancelled`, `checkins.rescheduled`, `sos.requested` |
| `journey_id` | uuid | |
| `check_in_id` | uuid null | `checkin.due` only |
| `version` | int | `journeys.version` after the change |
| `occurred_at` | timestamptz | UTC |
| `attempt` | int | `checkin.due` only |

Pull fallback: `GET /internal/v1/outbox?after=<id>` (bigserial cursor; a late-committing transaction can land behind the cursor, so consumers re-read `call-context` before acting; documented in `INTERNAL_API.md`).

New config **(proposed):** `REDIS_URL`, `OUTBOX_RELAY_ENABLED`, `OUTBOX_RELAY_BATCH` (e.g. 100), `CHECKIN_STUCK_MIN` (15).

### Status (audit §3.10, §3.11)
| Item | Status |
|---|---|
| Worker tick, advisory lock, activate, expire, lease release | ✅ |
| Outbox rows in the same transaction, four topics | ✅ |
| `checkin.due` topic and unique `(check_in_id, attempt)` | ❌ |
| Relay to Redis, `delivered_at` | ❌ no Redis client, no `REDIS_URL` |
| Shared payload shape (`type`, `version`, `occurred_at`, `check_in_id`, `attempt`) | 🟡 only `journey_id` (+ `version`, `status` on journey topics) |
| Stuck `in_progress` timeout | ❌ |

### What's left
1. **P0:** agree the event schema and write it into `INTERNAL_API.md`; make every outbox payload match it.
2. **P0:** `checkin.due` in the tick, with `check_in_id` and `attempt` columns (or a `dedupe_key`) on `outbox_events` and a unique index.
3. **P0:** the relay loop with `redis` added as a dependency.
4. **P1:** stuck `in_progress` timeout.
5. Tests for each topic's payload contents.

---

## 9. Internal API (`/internal/v1`)

### What it does
The only way the voice service touches NightShift data. It reads journeys and check-ins and writes outcomes, events, changes, escalations and SOS back. It never edits journey fields directly (spec §7, split §6.2).

### Key rules
- **Auth:** `Authorization: Bearer <token>`, compared in constant time against `INTERNAL_API_TOKENS` (two accepted at once so one can be rotated). No cookies, no CORS.
- **Every event written here has `actor=calling_service`** (traveller-spoken changes use `traveller_voice_call`).
- **Claim and lease:** `POST /checkins/{id}/claim` takes `SELECT … FOR UPDATE SKIP LOCKED`, sets `claimed_by`, `claimed_at` and `lease_expires_at` (10 to 900 s). `409` if another worker holds it, the check-in isn't `pending`, or the journey isn't `active`. An expired lease returns the row to `pending` (worker). Because the claim is atomic, the Redis stream and the voice service's sweeper can never both call the same check-in.
- **Leases only cover `claimed`.** An `in_progress` row is never returned by `/checkins/due` and never re-claimed; the stuck-call timeout handles a crash (proposed, split Q6).
- **Outcome idempotency:** a repeat of the same `(id, attempt, status)` returns the same result. **(proposed)** Make it a DB constraint too.
- **`Idempotency-Key` on every write (proposed, split §5.10):** the voice service sends `<call_sid>:<action>` (e.g. `CA123:outcome:1`). The server stores key, endpoint, request hash, status and response for 24 hours, and returns the stored response on a repeat. A repeat with a different body returns `422`.
- **Before every call** the voice service re-reads `call-context` and skips if the journey isn't `active` or the check-in is `superseded`.
- **Outcome after the journey ended** is stored on the check-in but doesn't change journey status (spec §7).

```mermaid
sequenceDiagram
    autonumber
    participant V as Voice service
    participant I as /internal/v1
    participant K as idempotency_keys (proposed)
    participant D as app/domain
    participant P as Postgres

    V->>I: POST /checkins/{id}/claim {worker_id, lease_sec}
    I->>P: FOR UPDATE SKIP LOCKED, pending and journey active
    I-->>V: 200 claimed, or 409 taken
    V->>I: GET /journeys/{id}/call-context
    I-->>V: traveller, journey, contact + consent, retry policy, version
    V->>I: POST /checkins/{id}/started {call_sid}, Idempotency-Key
    I->>K: key seen? return stored response
    I->>P: in_progress
    I-->>V: 200
    V->>I: POST /checkins/{id}/outcome {status, attempt, call_sid}, Idempotency-Key
    I->>D: record outcome
    D->>P: check_ins row + journey_events, actor calling_service
    I->>K: store response for 24 h
    I-->>V: 200, a repeat returns the same 200
```

### Interfaces: every route

| Method | Path | Body | Does | Status | Gap |
|---|---|---|---|---|---|
| `GET` | `/checkins/due?before=&limit=50` | | `pending` rows on `active` journeys | 🟡 | Doesn't return retry-eligible rows |
| `POST` | `/checkins/{id}/claim` | `{worker_id, lease_sec}` | Atomic claim with lease | ✅ | Retry claim (attempt N+1) not allowed |
| `POST` | `/checkins/{id}/started` | `{call_sid}` | → `in_progress` | 🟡 | Only from `claimed`/`in_progress`; a retry can't post it |
| `POST` | `/checkins/{id}/outcome` | `{status, attempt, call_sid, detail, occurred_at}` | Outcome + event | 🟡 | Accepts outcome on a never-claimed row; returns `409` (not "store") when journey ended while claimed; tuple not a DB constraint |
| `GET` | `/journeys/{id}/call-context` | | Name, language, timezone, phone, origin, destination, ETA, last confirmed check-in, contact with consent, retry policy, travel mode, check-ins, last 10 events, version | ✅ | `500` from an `assert` on a draft with no contact; should be `409` |
| `POST` | `/journeys/{id}/changes` | `JourneyChangeSet`, `base_version` | Same domain function, `source=voice_call` | ✅ | |
| `POST` | `/journeys/{id}/proposals/{pid}/apply` | | Traveller confirmed on the call | ✅ | |
| `POST` | `/journeys/{id}/escalate` | `{reason: missed_checkins or sos, detail}` | → `escalated` + event + outbox | 🟡 | Not idempotent |
| `POST` | `/journeys/{id}/events` | `{kind, provenance, summary, data}` | Append notes (`contact_sms_sent`, `contact_called`, `escalation_skipped`) | ✅ | Not idempotent without the key |
| `POST` | `/journeys/{id}/sos` | `{note}` | Voice SOS on a call | 🟡 | No journey status check (§12) |
| `GET` | `/outbox?after=<id>` | | Pull fallback and replay | ✅ | Keep or drop decided in split Q2 |
| all writes | `Idempotency-Key` header | | Replay-safe writes | ❌ | Whole feature |

**Retry path (proposed, split Q5):** `/checkins/due` also returns rows whose status is `no_answer`, `unreachable`, `failed` or `uncertain`, with `attempt < retry_attempts` and `outcome_at + retry_gap_min <= now`, on `active` journeys. `claim` accepts such a row and sets `attempt = attempt + 1`; `started` and `outcome` then work as for a first attempt. The voice service's Redis retry set stays the fast path; this makes the sweeper a safety net for retries too, so a voice-service crash mid-retry doesn't lose the retry.

### Status
Summary from audit §3.9 and §4: core routes ✅; idempotency keys ❌; retry path ❌; stuck-call timeout ❌; private network ❌.

### What's left
1. **P0:** retry path above, documented in `INTERNAL_API.md`.
2. **P1:** `Idempotency-Key` middleware on `/internal/v1` writes + `idempotency_keys` table (24 h retention, nightly cleanup in the worker).
3. **P1:** idempotent escalate; outcome on an ended journey stored instead of `409` (or change the spec); `call-context` `409` instead of `500`.
4. **P1:** refuse an outcome on a row that was never claimed (or record it with a warning event).
5. Update `INTERNAL_API.md`: Redis Streams, `checkin.due`, event schema, `Idempotency-Key`, retries with claim and `started`.

---

## 10. Web voice agent and tools

### What it does
Lets the traveller create or change a journey by speaking in the browser. It fills the draft live on screen, asks only for what is missing, and never starts a journey by itself (spec §8). It stays in the web app because it is a thin UI helper over the domain layer that authenticates with the user's session (split §4.6).

### Key rules
- **A spoken yes never confirms.** `request_on_screen_confirmation` only pulses the **Start journey** button. The page's `journey_confirmed` message is checked against the DB.
- **Tools call `app/domain`, never the DB**, and are scoped to the user from the voice token. The LLM never sees or supplies a `user_id`.
- **Times come from `resolve_time`** (deterministic `dateparser` in the user's timezone). The LLM never computes times. Tool arguments are English even when the conversation isn't (DECISIONS).
- **Contacts resolve by exact name, relationship or alias**; fuzzy matches only above a threshold, otherwise candidates come back and the agent lists saved contacts.
- **Model:** `gpt-6-luna` on Chat Completions with `reasoning_effort="none"`, required for tool calling and tested. No Realtime API, so the pipeline stays cascaded.
- **Prompt caching:** stable system prompt and tool schemas first; per-session context (local time, contacts, defaults) in a second message.
- **Language:** ⚪ the agent replies in the profile's `preferred_language` (English or Hindi), and still understands English, Hindi and Hinglish.
- **Limits:** 90 s idle, 10 min total, one pipeline per websocket. On deploy, draining refuses new sessions with close code `1013`; a bad token closes with `4401`.
- RTVI messages are hints. REST is the source of truth; the page re-fetches on reconnect.

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser VoicePanel
    participant R as /api/v1/voice/sessions
    participant W as /ws/voice
    participant L as gpt-6-luna
    participant D as app/domain

    B->>R: POST {purpose create_journey or modify_journey, journey_id}
    R-->>B: {ws_url, token 60 s single use, expires_at}
    B->>W: connect with token, protobuf frames, 16 kHz
    W->>W: check hash, mark used, build pipeline
    loop each turn
        B->>W: audio
        W->>L: transcript + tools
        L->>W: tool call, e.g. update_journey_draft
        W->>D: update_draft
        D-->>W: draft + missing_fields
        W-->>B: RTVI draft_updated, card fills in
    end
    L->>W: request_on_screen_confirmation
    W-->>B: RTVI confirm_requested, button pulses
    B->>B: traveller taps Start journey
    B->>R: POST /journeys/{id}/confirm (REST, not voice)
```

### Interfaces
| Tool | Calls | RTVI message |
|---|---|---|
| `get_traveller_context` | users, contacts, journeys | |
| `update_journey_draft` | `create_draft` / `update_draft`, `resolve_contact_ref` | `draft_updated` |
| `resolve_time` | `dateparser` | |
| `request_on_screen_confirmation` | none | `confirm_requested` |
| `propose_journey_changes` | `propose_changes` | `journey_updated`, `proposal_created` |
| `revert_last_change` | `revert_last_change` | `journey_updated` |
| `request_sos` | `request_sos` | `sos_recorded` |

Routes: `POST /api/v1/voice/sessions`, `WS /ws/voice`. Code: `app/voice/session.py`, `services.py` (STT/TTS factories from `STT_PROVIDER`, `TTS_PROVIDER`; Sarvam `codemix`, `bulbul:v4-flash` set explicitly), `tools.py`, `prompts.py`. Frontend: `components/voice/VoicePanel.tsx`, `DraftJourneyCard.tsx`, `CompanionOrb.tsx`. Eval: `web-service/evals/journey_nlu.py` (not in CI).

### Status (audit §3.7)
✅ Everything in spec §8, including the reasoning-effort test, provider switching and the single-use token test. ⚪ Pipecat 1.18 `PipelineWorker`/`WorkerRunner` instead of `PipelineTask`. 🟡 Smart turn detection not wired. Known gap: AssemblyAI TTS has no Hindi voice.

### What's left
1. Wire Pipecat smart turn detection if it helps latency (P2).
2. Run the eval with Hindi and Hinglish utterances (spec §10) and keep it green as prompts change.

---

## 11. Dashboard REST and SSE

### What it does
Shows the active journey (destination, ETA, next check-in, contact, quick actions), upcoming journeys and history, and updates live within 2 seconds when anything changes the journey, including the voice service (spec §6, M4).

### Key rules
- REST is the truth; the stream is only a nudge. On `{"changed": true}` the page re-fetches.
- ⚪ **One stream per user** at `GET /api/v1/journeys/stream`, not one per journey. The dashboard and the detail page share it.
- Plain `StreamingResponse` with `Cache-Control: no-cache, no-transform`, so the Next rewrite doesn't gzip and buffer it. Clients re-fetch when the stream (re)opens.
- Statuses `scheduled`, `active`, `completed`, `escalated` and `cancelled` render distinctly.
- History pages by `created_at desc` with a cursor.

```mermaid
sequenceDiagram
    autonumber
    participant B as Dashboard
    participant S as /journeys/stream
    participant P as Postgres
    participant X as Any writer: form, voice, internal API

    B->>S: EventSource open
    B->>B: re-fetch on open
    loop every 1 s per connection
        S->>P: max updated_at, count, max event created_at
        alt signal changed
            S-->>B: data changed true
            B->>B: GET /journeys/active, /journeys/{id}
        end
    end
    X->>P: change + event in one transaction
    Note over S,P: proposed: NOTIFY journeys_user on commit,<br/>stream LISTENs instead of polling
```

### Interfaces
| Method | Path |
|---|---|
| `GET` | `/api/v1/journeys?status=active,scheduled` or `?history&cursor=` |
| `GET` | `/api/v1/journeys/active` (with `next_checkin_at`, or `null`) |
| `GET` | `/api/v1/journeys/{id}` (journey, check-ins, events, open proposal) |
| `GET` | `/api/v1/journeys/stream` (SSE) |

Frontend: `app/(app)/dashboard`, `app/(app)/journeys`, `components/journey/LiveJourneyCard.tsx`, `CheckInRing.tsx`, `EventTimeline.tsx`, `JourneyActions.tsx`, `SosButton.tsx`, `lib/hooks.ts`. API types generated from OpenAPI (`pnpm gen:api`).

### Status (audit §3.8)
✅ Works end to end, with Playwright happy paths. 🟡 The signal ignores `check_ins` changes, so "call in progress" doesn't appear until an outcome event lands. 🟡 One query per open dashboard per second. ❌ No test covers the stream.

### What's left
1. Include `check_ins.updated_at` (or a claim/started event) in the signal, so the dashboard can show "calling you now".
2. **(proposed)** Switch to Postgres `LISTEN/NOTIFY` on a per-user channel, sent from `events.touch`, before dashboards multiply.
3. A stream test.

---

## 12. SOS handling

### What it does
Records a request for help from the app or the browser voice agent, and texts the contact, and hands it to the voice service, which places the call (split §4.8, §5.8). The web app never places a call itself.

### Key rules
- `request_sos` writes a `help_requested` event (`provenance=user_reported`) and an `sos.requested` outbox row in one transaction. The relay sends it to `voice:sos`, which the voice service reads first.
- **Honest copy only** (spec §9 rule 7). "We're alerting Priya. If you are in immediate danger, call 112", or that nobody can be alerted. The agent also tells the traveller to call 112 if in immediate danger and never says help is on the way.
- SOS records; it does not set `escalated`. Only the voice service, through `/escalate`, does that (DECISIONS).
- **(proposed)** SOS is accepted only on `scheduled`, `active` or `escalated` journeys. On a draft, completed or cancelled journey it returns `409` with copy pointing to 112, so a finished journey can never alert a contact.
- **(proposed)** SOS bumps `version` and the outbox payload carries it, so consumers can order it against `journey.updated`.
- **(proposed)** A repeat SOS within 60 s on the same journey is folded into the first (no duplicate alert), but still logged.

```mermaid
flowchart LR
    APP["SOS button or<br/>request_sos tool"] --> CHK{"journey open?<br/>(proposed)"}
    CHK -- "no" --> REF["409 + call 112 copy"]
    CHK -- "yes" --> TX["one transaction:<br/>help_requested event,<br/>version + 1 (proposed),<br/>sos.requested outbox"]
    TX --> COPY["honest copy to traveller"]
    TX -.-> RELAY["relay XADD voice:sos<br/>(proposed)"]
    RELAY -.-> VS["voice service escalates,<br/>calls /escalate, writes events"]
    VS -.-> DASH["dashboard shows escalated<br/>through SSE"]
```

### Interfaces
`POST /api/v1/journeys/{id}/sos`, `POST /internal/v1/journeys/{id}/sos`, voice tool `request_sos`. Domain `journeys.request_sos`, `alerts.open_alert`.

### Status (audit §3.3)
✅ Records and returns honest copy. 🟡 No journey status check. 🟡 No version bump or version in the payload. ❌ Relay (§8).

### What's left
1. **P1, safety:** limit SOS to open journeys, or record an explicit decision in `DECISIONS.md`.
2. Bump or carry `version` on `sos.requested`.
3. Swap the honest copy once the voice service confirms a real alert (the copy must follow what actually happened, from the events the voice service writes back).
4. Decide split Q8: does an app SOS call the traveller first, or go straight to the contact?

---

## 13. Data model

### What it does
The web app owns the Postgres schema. The voice service has no ORM models and no migrations, and gets a read-only role on a few views at most (split §4.9, Q1).

### Key rules
- All timestamps `timestamptz` in UTC, shown in the user's timezone. ⚪ ids are `uuid4`.
- `journey_events` is append-only, never updated. `provenance` (`user_confirmed`, `system_generated`, `user_reported`, `estimated_or_unavailable`) and `actor` stay separate.
- Per-journey settings are columns on `journeys`, never read from the profile after creation.
- Location columns (`origin_geo`, `destination_geo`, `last_location`) exist and stay empty until iteration 4. Location is never shown as confirmed when unavailable.

```mermaid
erDiagram
    users ||--o{ auth_sessions : has
    users ||--o{ voice_session_tokens : has
    users ||--|| journey_defaults : has
    users ||--o{ emergency_contacts : owns
    users ||--o{ journeys : owns
    emergency_contacts ||--o{ journeys : "escalation contact"
    emergency_contacts ||--o{ contact_invitations : "proposed, iter 4"
    journeys ||--o{ journey_events : logs
    journeys ||--o{ journey_changes : proposes
    journeys ||--o{ check_ins : schedules
    journeys ||--o{ outbox_events : emits
    check_ins ||--o{ outbox_events : "checkin.due, proposed"

    users {
        uuid id PK
        text email UK
        text password_hash
        text phone_e164
        text timezone
        text preferred_language
        text escalation_preference
    }
    emergency_contacts {
        uuid id PK
        uuid user_id FK
        text phone_e164
        text relationship
        text_array aliases
        int priority
        enum consent_status
        timestamptz deleted_at
    }
    journeys {
        uuid id PK
        uuid user_id FK
        enum status
        int version
        timestamptz start_at
        timestamptz expected_arrival_at
        int checkin_interval_min
        int checkin_count
        int retry_attempts
        int retry_gap_min
        uuid escalation_contact_id FK
    }
    check_ins {
        uuid id PK
        uuid journey_id FK
        int seq
        timestamptz due_at
        enum status
        int attempt
        text claimed_by
        timestamptz lease_expires_at
        text call_sid
        jsonb outcome_detail
    }
    journey_events {
        uuid id PK
        uuid journey_id FK
        text kind
        enum provenance
        enum actor
        int journey_version
    }
    journey_changes {
        uuid id PK
        uuid journey_id FK
        enum status
        jsonb change
        jsonb before
        int base_version
    }
    outbox_events {
        bigint id PK
        text topic
        jsonb payload
        uuid check_in_id "proposed"
        int attempt "proposed"
        timestamptz delivered_at
    }
    idempotency_keys {
        text key PK "proposed"
        text endpoint
        text request_hash
        int status_code
        jsonb response
        timestamptz created_at
    }
    auth_sessions {
        uuid id PK
        text refresh_token_hash UK
        timestamptz revoked_at
    }
    voice_session_tokens {
        text token_hash PK
        text purpose
        timestamptz used_at
    }
    journey_defaults {
        uuid user_id PK
        int checkin_interval_min
        int checkin_count
    }
    contact_invitations {
        uuid id PK "proposed"
        uuid contact_id FK
        text token_hash
        timestamptz expires_at
    }
```

### Key constraints and indexes
| Constraint | Status |
|---|---|
| Partial unique: one `active` journey per user | ✅ |
| Check: confirmed journey has all required fields | ✅ |
| Partial unique `(user_id, phone_e164)` among live contacts | ✅ |
| Index `check_ins (status, due_at)` | ✅ |
| Unique `auth_sessions.refresh_token_hash` | ✅ |
| Unique `outbox_events (check_in_id, attempt)` where topic is `checkin.due` | ❌ (proposed) |
| Index `outbox_events (id) where delivered_at is null` | ❌ (proposed, for the relay) |
| Unique `check_ins (id, attempt)` outcome guard, or an `check_in_attempts` history table | ❌ (proposed; today a retry overwrites the earlier attempt's outcome on the same row, so the per-attempt history lives only in events) |
| `idempotency_keys` table | ❌ (proposed) |

### Status
✅ Every spec table (audit §3.1). 🟡 `outbox_events` lacks the dedupe columns. ❌ `idempotency_keys`.

### What's left
The proposed rows above, delivered through migrations (§16). Decide whether per-attempt outcomes need their own table before real calls.

---

## 14. Security

### What it does
Keeps one traveller's data away from everyone else, keeps the internal API private, and keeps personal data out of logs and traces.

### Key rules
| Concern | Rule | Status |
|---|---|---|
| Tenant isolation | Every query scoped by `user_id`; cross-user access returns `404` (tested) | ✅ |
| Session cookies | `HttpOnly`, `SameSite=Lax`, `Secure` outside local | ✅ |
| CSRF | Double submit on cookie-authenticated writes | ✅ |
| CORS | ⚪ None: Next rewrites `/api/*`, so cookies are first-party | ✅ |
| Voice websocket | One-time 60 s token in the query string, stored hashed, single use | ✅ |
| Internal API | Bearer token, constant-time compare, two tokens for rotation | ✅ |
| Internal API network | Reachable only from the voice service (Render private network) | ❌ deploy config |
| Secrets | Real `JWT_SECRET` and internal tokens required outside local; secrets only in env, never in code | ✅ |
| Brute force | Rate limits on sign-in and sign-up | 🟡 per instance |
| Session theft | Refresh-token reuse detection | ❌ |
| Errors | RFC 9457 problem details; extras can't override `type`, `title`, `status`, `detail` | ✅ |
| PII in traces | Phone numbers masked at export across every span attribute; fails closed (batch dropped) | ✅ |
| PII in logs | **(proposed)** the same masking on application logs | ❌ |
| Consent | Pending or declined contacts never receive journey or location data | 🔮 iteration 4 |
| Data retention | **(proposed)** decide retention for events, `outcome_detail` transcript snippets and Langfuse (split Q12) | ❌ |

### What's left
1. Put `/internal/v1` on the Render private network, and **(proposed)** refuse internal routes on the public hostname at the app level too.
2. Refresh-token reuse detection.
3. Shared rate limiter (Postgres or Redis).
4. Retention policy and a cleanup job.

---

## 15. Observability

### What it does
Traces every browser voice session in Langfuse and exposes health checks. The voice service traces its own calls (split §5.11).

### Key rules
- ⚪ The **Langfuse SDK** (not a hand-built OTLP exporter) registers the tracer provider Pipecat writes to. Pipecat scopes are allowed through explicitly (`should_export_span`, tested).
- One trace per voice session. Attributes via `propagate_attributes`: internal `user_id` only (never email or phone), `journey_id` (empty for create sessions until the draft exists), `call_type` (`web_create_journey`, `web_modify_journey`), `stt_provider`, `tts_provider`, `language`.
- Phone numbers masked at export (`mask_otel_spans`, libphonenumber, region `IN` assumed).
- Empty Langfuse keys mean nothing is traced or sent.
- `GET /healthz` (process up) and `GET /readyz` (DB reachable).

### Interfaces
`app/observability.py` (`setup`, `shutdown`, masking), `/healthz`, `/readyz`, eval runs as Langfuse experiments.

### Status
✅ All of the above (audit §3.7, §3.12).

### What's left (proposed)
| Metric or signal | Why |
|---|---|
| Worker tick duration and last-tick timestamp in `/readyz` | Catch a stuck or missing scheduler |
| Outbox lag: oldest undelivered row age, undelivered count | Shows Redis or relay trouble before calls go late |
| `checkin.due` to `claim` latency | The web half of split's due-to-dial metric |
| Leases expired, stuck `in_progress` timeouts | Signs the voice service is crashing |
| Internal API `409` rate on claim, idempotent replays | Expected low; spikes mean duplicate consumers |
| Structured JSON logs with request id and masked PII | Incident debugging across both services |
| Alert when an `sos.requested` row is undelivered for more than 30 s | Safety-critical path |

---

## 16. Migrations and deployment

### What it does
Gets schema changes safely onto Neon and runs the service on Render with the frontend on Vercel (spec §13, stack §4).

### Key rules
- ⚪ **No migration tool today.** `db.create_tables()` runs `metadata.create_all` at startup, which creates what's missing and never alters an existing table. This was the product owner's instruction (DECISIONS).
- **Neon** is the cloud Postgres; `DATABASE_URL` takes Neon's string as printed (`asyncpg_url` handles `sslmode` and drops `channel_binding`). Use the direct host, not `-pooler`, while there is one instance. `pool_pre_ping` stays on.
- **Backend on a Render paid instance** (free instances sleep and would miss check-ins). Websockets have no fixed time limit. On deploy Render gives 30 s of graceful shutdown (up to 300 s): stop new voice sessions (`1013`) and let open ones finish.
- **Frontend on Vercel.** Never host the voice websocket on Vercel (connections close at the function's max duration).
- **One scheduler.** In-process with the advisory lock (`RUN_WORKER=true`), or a separate Render background worker. Either way only one tick runs at a time.
- **CI** (GitHub Actions, Postgres 17): `ruff check`, `ruff format --check`, `mypy app/domain app/observability.py`, `pytest`, then `pnpm lint`, `pnpm typecheck`, Playwright against a live API. `requirements.txt` lists the direct runtime dependencies; `uv.lock` pins the locked environment.

```mermaid
flowchart LR
    DEV["PR"] --> CI["GitHub Actions<br/>ruff, mypy, pytest,<br/>pnpm lint, typecheck, Playwright"]
    CI --> MIG["apply migrations to Neon<br/>(proposed: alembic upgrade head<br/>as Render pre-deploy command)"]
    MIG --> API["Render web service<br/>FastAPI + worker,<br/>graceful drain"]
    MIG --> WK["optional Render<br/>background worker"]
    CI --> FE["Vercel<br/>Next.js, API_ORIGIN"]
    API --> NEON[("Neon Postgres")]
    API -.-> RD[("Managed Redis with AOF<br/>(proposed)")]
    API -. "private network (proposed)" .- VS["Voice service"]
```

### Status
| Item | Status |
|---|---|
| Migration tool | ⚪/❌ none; manual `ALTER` on Neon for any change to an existing table |
| Tests against a migrated schema | ❌ |
| CI | ✅ |
| Neon config | ✅ |
| Render and Vercel deploy config (`render.yaml`, env, private network) | ❌ |
| Graceful voice drain on shutdown | ✅ |

### What's left
1. **P0: add migrations before the voice-service changes land.** Items in §8, §9 and §13 alter existing tables (`outbox_events`, `check_ins`). Recommend **(proposed)** Alembic with a baseline revision generated from today's models, `create_tables()` kept only for tests, and `alembic upgrade head` as Render's pre-deploy command. If the owner prefers to keep no tool, the minimum is numbered SQL files in `web-service/migrations/` applied by a small script that records them in a `schema_migrations` table. Either way, this reverses a recorded decision and needs the owner's yes.
2. `render.yaml` (web service, optional worker, Redis, env groups, private service for `/internal/v1`).
3. Switch to Neon's pooler and a shared rate limiter before running several instances.

---

## 17. Combined backlog, in priority order

**P0: blocks the voice service**

| # | Item | Area |
|---|---|---|
| 1 | Agree the stream event schema; make every outbox payload match; write it into `INTERNAL_API.md` | §8 |
| 2 | Add migrations (Alembic or numbered SQL), owner sign-off needed | §16 |
| 3 | `checkin.due` in the worker tick, dedupe columns and unique index on `outbox_events` | §8, §13 |
| 4 | Outbox relay to Redis Streams (`REDIS_URL`, `voice:sos`, `voice:checkins`, `delivered_at`) | §8 |
| 5 | Crash-safe retry path: retry-eligible rows in `/checkins/due`, claim and `started` for attempt N+1 | §9 |

**P1: before real calls**

| # | Item | Area |
|---|---|---|
| 6 | `Idempotency-Key` on internal writes + `idempotency_keys` table | §9, §13 |
| 7 | Idempotent `escalate` | §5, §9 |
| 8 | SOS limited to open journeys; version on `sos.requested` | §12 |
| 9 | Stuck `in_progress` timeout (15 min → `failed`) | §8, §9 |
| 10 | Outcome on an ended journey stored, not `409`; refuse outcome on a never-claimed row | §9 |
| 11 | `call-context` returns `409`, not `500`, on a draft | §9 |
| 12 | `/internal/v1` on the Render private network | §14, §16 |

**P2: hardening**

| # | Item | Area |
|---|---|---|
| 13 | Tests: SSE stream, outbox payloads per topic, retries, SOS on finished journeys, confirm race | §5, §8, §11 |
| 14 | `If-Match` on cancel, complete, revert, proposal apply | §6 |
| 15 | Refresh-token reuse detection; shared rate limiter | §2, §14 |
| 16 | SSE: include check-in changes, move to `LISTEN/NOTIFY` | §11 |
| 17 | Service metrics and structured logs | §15 |
| 18 | Smart turn detection; Hindi and Hinglish eval | §10 |

**Iteration 4**

| # | Item | Area |
|---|---|---|
| 19 | Consent invitations, accept, decline, revoke, expiry; gate narrows to `accepted` | §4 |
| 20 | Escalation fallback to the next eligible contact by `priority` | §3, §4 |
| 21 | Location capture and display with honest provenance | §13 |

---

## 18. Diagram index

| Diagram | Section |
|---|---|
| Inside the service | §1.1 |
| Sign-in, CSRF and refresh (sequence) | §2 |
| Consent lifecycle (state, proposed) | §4 |
| Journey state machine | §5 |
| Change proposal flow | §6 |
| Schedule recompute | §7 |
| Check-in row lifecycle (state, partly proposed) | §7 |
| Worker tick, outbox and relay | §8 |
| Internal API claim to outcome (sequence) | §9 |
| Browser voice session (sequence) | §10 |
| Dashboard SSE (sequence) | §11 |
| SOS flow | §12 |
| Data model (ER) | §13 |
| Deploy pipeline | §16 |
