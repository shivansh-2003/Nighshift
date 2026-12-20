# NightShift Web App Service: Build Spec for Claude Code

> **How to use this file:** give it to Claude Code at the root of an empty repository and say:
> *"Read `NightShift-WebApp-Build-Spec.md` and build it milestone by milestone. Stop at the end of each milestone, run the acceptance checks, and show me the results before starting the next one."*

**Version:** v1, 12 Dec 2026
**Owner:** shivansh
**Iteration:** 2 of the NightShift plan ("Web app"), with the interfaces iteration 3 (real phone calls) and iteration 4 (consent) will plug into.
**Related docs:** `NightShift-Tech-Stack.md`, `NightShift-Product-Ideation.md`, `nightshift-requirements/index.html`.

---

## 0. Instructions to Claude Code (read first)

You are building the **NightShift web app service**: a FastAPI backend plus a web frontend where a traveller signs in, manages emergency contacts and defaults, creates journeys by form or by voice, sees their journeys on a dashboard, and changes an active journey mid-way.

Working rules:

1. **Build in the milestone order in §11.** Each milestone must run end to end and pass its acceptance checks before the next one starts.
2. **One domain layer.** All journey logic (create, confirm, modify, cancel, complete, status transitions, check-in schedule) lives in one service module (`app/domain/journeys.py`). REST routes, voice tools, and the internal API for the calling service all call that module. Never put journey rules in a route handler or a Pipecat tool function.
3. **Text and voice create the same journey.** The voice agent only fills in a **draft** journey through the same domain functions the form uses. The traveller confirms on screen before anything starts.
4. **This service is the source of truth** for users, contacts, journeys, check-in schedules and the journey event log. The future calling service only reads journeys and writes outcomes back through the internal API in §7.
5. **Verify library APIs against the installed version** before writing code that depends on them (Pipecat in particular moves fast). If something in this spec doesn't match the current API, follow the library and note the difference in `docs/DECISIONS.md`.
6. **Never invent safety behaviour.** Follow the safety rules in §9 exactly. When unsure, ask me instead of guessing.
7. Keep a running `docs/DECISIONS.md` (choices made, with a one-line reason) and keep `README.md` accurate for local setup.
8. Write tests as you go (§10). Don't skip or weaken a test to make it pass.

**A note on names:** the voice notes said "Fastware" and "Pipecut". These mean **FastAPI** (backend and authentication) and **Pipecat** (voice orchestration).

---

## 1. Goals and non-goals

### Goals (this build)
- Sign-up, sign-in, sign-out, handled by the FastAPI backend.
- A traveller profile: name, phone (E.164), timezone, preferred language, location-sharing choice, notification channels, general escalation preference.
- Emergency contacts: add, edit, remove, reuse across journeys.
- Default journey preferences that prefill new journeys (call interval, number of calls, retries, default contact).
- A typed journey form with a review-and-confirm step.
- A dashboard: the active journey with its next check-in time, upcoming (scheduled) journeys, and history (completed, escalated, cancelled).
- Voice journey creation in the browser: the traveller speaks, the agent fills in the draft live on screen, asks for anything missing, and the traveller confirms on screen.
- Mid-journey changes ("give me 20 more minutes", "change my destination to my friend's house", "if I don't answer, call my sister") from the web, by form or by voice, all applied to the same journey.
- Cancel and complete ("I'm home") a journey.
- A journey event log on every journey.
- An internal, service-authenticated API for the calling service (§7).
- Langfuse tracing on every voice session.

### Non-goals (later iterations, but leave the hooks)
- Real outbound phone calls, Twilio, SMS, retries, escalation execution (iteration 3, separate calling service).
- Consent invitations and the contact lifecycle (iteration 4). The `consent_status` column exists now and is left `NULL`.
- Map and live location (iteration 4). The `last_location` fields exist now and stay empty.
- Trusted-contact assistant, human handover, multi-stage journeys, more languages (iterations 4 and 5).

---

## 2. Stack

| Layer | Choice | Status |
|---|---|---|
| Backend | **FastAPI** + Pydantic v2, Python 3.12, `uv` | Decided |
| Auth | **Owned by FastAPI** (see §2.1) | Decided: FastAPI. Method open |
| Voice orchestration | **Pipecat** (`pipecat-ai`, cascaded STT → LLM → TTS) | Decided |
| Voice transport (browser) | `FastAPIWebsocketTransport` + `ProtobufFrameSerializer` on a FastAPI websocket route | Decided (tech stack §2.1) |
| Browser voice client | `@pipecat-ai/client-js` + `@pipecat-ai/client-react` + `@pipecat-ai/websocket-transport` | Recommended |
| LLM | OpenAI **`gpt-6-luna`** only, via Pipecat `OpenAILLMService` (Chat Completions) | Decided |
| STT | Pluggable: AssemblyAI, Sarvam, Smallest AI, ElevenLabs | Explore. Default to **Sarvam `saaras:v4`** with `mode="codemix"` for Hindi/Hinglish; one env var switches provider |
| TTS | Pluggable: Sarvam, Smallest AI, ElevenLabs, AssemblyAI TTS-1 | Explore. Default to **Sarvam `bulbul:v4-flash`** (set `model` explicitly; Pipecat defaults to v3) |
| Dialog flow | Plain Pipecat LLM + tools for this build; Pipecat Flows optional | Recommended (tech stack §3.2) |
| Observability | **Langfuse** via Pipecat OpenTelemetry tracing | Decided |
| Database | **Postgres** (Supabase or Neon in the cloud, Docker locally), SQLAlchemy 2.0 async + `asyncpg`, Alembic migrations | Open, recommended |
| Frontend | **Next.js** (App Router, TypeScript), Tailwind, shadcn/ui | Open, recommended |
| Hosting | Backend on **Render** (paid instance, websockets), frontend on **Vercel** | Open, recommended |
| Local dev | `docker compose` for Postgres; `uv run` backend; `pnpm dev` frontend | Recommended |

Versions checked on 12 Dec 2026: `pipecat-ai` 1.18.0, `pipecat-ai-flows` 1.4.0, `fastapi` 0.168.0, `langfuse` 5.3.0, `@pipecat-ai/client-js` 1.19.0, `@pipecat-ai/client-react` 1.12.1, `@pipecat-ai/websocket-transport` 1.9.0. Pin these (or newer) and verify the APIs used below against them.

### 2.1 Authentication (open choice, with a default)

FastAPI owns authentication. Build it behind an `AuthProvider` interface so the method can change without touching routes.

- **Default to build: first-party auth in FastAPI.** Email + password, hashed with Argon2 (`argon2-cffi` or `pwdlib`). Short-lived access JWT (15 min) and a rotating refresh token (30 days, stored hashed in `auth_sessions`), both in `HttpOnly`, `Secure`, `SameSite=Lax` cookies. CSRF protection on cookie-authenticated state-changing requests (double-submit token header). Rate-limit sign-in and sign-up.
- **Alternative (tech stack doc recommendation): Supabase Auth** if the database is on Supabase, or **Clerk** otherwise. FastAPI then only verifies the provider's JWT (JWKS) and maps `sub` to `users.id`. If chosen, implement as a second `AuthProvider`.
- **Phone verification:** store the phone in E.164 now (`phonenumbers` library). SMS OTP is a later add-on. Note: Twilio in India doesn't allow voice OTP, so plan SMS only.
- The voice websocket authenticates with a **one-time, 60-second voice session token** fetched over REST (cookies aren't reliable on cross-origin websockets).

Record the final choice in `docs/DECISIONS.md`.

---

## 3. Architecture

```
┌────────────────────────── Browser (Next.js on Vercel) ──────────────────────────┐
│  Sign-in · Profile · Contacts · Defaults · Journey form · Dashboard · Voice panel│
│        │ REST (cookies)                         │ WebSocket (protobuf frames)   │
└────────┼────────────────────────────────────────┼───────────────────────────────┘
         ▼                                        ▼
┌────────────────────── NightShift Web App Service (FastAPI on Render) ───────────┐
│  /api/v1/*  public REST           /ws/voice   Pipecat pipeline per session      │
│  /internal/v1/*  service-to-service (calling service)                           │
│                                                                                 │
│        ┌──────────── app/domain (journeys, contacts, users, schedule) ───────┐  │
│        │  single place for rules, state machine, event log, versioning      │  │
│        └────────────────────────────────┬───────────────────────────────────┘  │
│                                          ▼                                      │
│                                    Postgres                                     │
└─────────────────────────────────────────────────────────────────────────────────┘
         ▲  internal API (service token)
┌────────┴──────────── NightShift Calling Service (iteration 3, separate) ────────┐
│  Twilio calls · Pipecat over TwilioFrameSerializer · retries · SMS · escalation │
└─────────────────────────────────────────────────────────────────────────────────┘
```

Voice pipeline for `/ws/voice` (one per browser session):

```
FastAPIWebsocketTransport.input()  (ProtobufFrameSerializer, 16 kHz)
  → RTVIProcessor
  → STT (provider from env)
  → user context aggregator
  → OpenAILLMService(model="gpt-6-luna", tools = §8.3)
  → TTS (provider from env)
  → FastAPIWebsocketTransport.output()
  → assistant context aggregator
PipelineTask(..., enable_tracing=True, enable_metrics=True, observers=[RTVIObserver])
```

### 3.1 Repository layout

```
nightshift-webapp/
  web-service/
    pyproject.toml            # uv
    alembic/                  # migrations
    app/
      main.py                 # FastAPI app, routers, CORS, lifespan
      config.py               # pydantic-settings, all env vars
      db.py                   # async engine/session
      auth/                   # AuthProvider, routes, deps, tokens, CSRF
      models/                 # SQLAlchemy models
      schemas/                # Pydantic request/response models
      domain/
        users.py
        contacts.py
        journeys.py           # state machine, create/confirm/modify/cancel/complete
        schedule.py           # check-in schedule generation and recompute
        events.py             # journey event log
        nlu_types.py          # typed "journey change" objects shared by form and voice
      api/v1/                 # public routes
      api/internal/           # calling-service routes (service token)
      voice/
        session.py            # /ws/voice route, token check, pipeline build
        services.py           # STT/TTS/LLM factories from env
        prompts.py            # system prompts (stable prefix for caching)
        tools.py              # tool schemas + handlers → app/domain
        ui_events.py          # RTVI server messages to the browser
        tracing.py            # Langfuse OTLP setup
    tests/
  web/
    package.json              # Next.js, TS, Tailwind, shadcn/ui, Pipecat client
    app/(auth)/sign-in, sign-up
    app/(app)/dashboard, journeys/new, journeys/[id], contacts, settings
    components/voice/VoicePanel.tsx, DraftJourneyCard.tsx
    lib/api.ts                # typed client generated from FastAPI OpenAPI
  docker-compose.yml          # postgres:17
  docs/DECISIONS.md
  docs/INTERNAL_API.md        # contract for the calling service
  README.md
  .env.example
```

Generate the frontend's API types from FastAPI's OpenAPI schema (`openapi-typescript`) so both sides stay in sync.

---

## 4. Data model (Postgres)

All timestamps are `timestamptz`, stored in UTC. Display in the user's `timezone`. All ids are UUIDv7 (or v4). Every table has `created_at`, `updated_at`.

### 4.1 Tables

**users**
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| email | citext unique | |
| password_hash | text null | null if an external provider is used |
| display_name | text | |
| phone_e164 | text null | validated E.164 |
| phone_verified_at | timestamptz null | for later SMS OTP |
| timezone | text | IANA, e.g. `Asia/Kolkata`; default from browser |
| preferred_language | text | `en`, `hi`, … default `en` |
| location_sharing_default | enum(`off`,`during_active_journey`) | default `during_active_journey` |
| notification_channels | text[] | subset of `sms`,`voice_call`; default `{sms}` |
| escalation_preference | enum(`sms_only`,`sms_then_call`) | default `sms_then_call` |

**auth_sessions** (first-party auth): `id`, `user_id`, `refresh_token_hash`, `expires_at`, `revoked_at`, `user_agent`, `ip`.

**voice_session_tokens**: `token_hash`, `user_id`, `purpose` (`create_journey` | `modify_journey`), `journey_id null`, `expires_at`, `used_at`.

**emergency_contacts**
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| user_id | uuid fk | owner |
| name | text | |
| phone_e164 | text | unique per user |
| relationship | text null | "sister", "friend"; used for voice matching |
| aliases | text[] | extra spoken names, e.g. `{"didi"}` |
| preferred_language | text null | used in iteration 5 |
| priority | int | lower = called first |
| consent_status | enum null | `pending`,`accepted`,`declined`,`expired`,`revoked`,`suspended`; **NULL in this build** |
| consent_updated_at | timestamptz null | iteration 4 |
| deleted_at | timestamptz null | soft delete; historical journeys keep pointing at it |

**journey_defaults** (one row per user): `checkin_interval_min` (default 15), `checkin_count` (default 3), `retry_attempts` (default 2), `retry_gap_min` (default 3), `default_contact_id null`, `share_location` bool.

**journeys**
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| user_id | uuid fk | |
| status | enum | see §4.2 |
| version | int | optimistic concurrency; +1 on every change |
| origin_label | text | "Office" |
| destination_label | text | "Home" |
| origin_geo / destination_geo | jsonb null | `{lat,lng,place_id}`; iteration 4 |
| start_at | timestamptz | when monitoring starts (now or later) |
| expected_duration_min | int null | one of duration or arrival must be set |
| expected_arrival_at | timestamptz | always stored (computed from duration if needed) |
| checkin_interval_min | int | per journey, never read from profile after creation |
| checkin_count | int | scheduled calls, **not retries** |
| retry_attempts | int | retries after a missed check-in |
| retry_gap_min | int | |
| escalation_contact_id | uuid fk null | |
| share_location | bool | |
| travel_mode | text null | optional: `cab`,`auto`,`metro`,`bus`,`walk`,`own_vehicle`,`friend`,`mixed`,`other` |
| instructions | text null | free text from the traveller |
| created_via | enum(`form`,`voice_web`,`voice_call`) | |
| last_location | jsonb null | `{lat,lng,accuracy_m,recorded_at,source}`; iteration 4 |
| started_at / completed_at / cancelled_at / escalated_at | timestamptz null | |

**journey_events** (append-only, never updated)
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| journey_id | uuid fk | |
| occurred_at | timestamptz | |
| kind | text | e.g. `journey_created`, `journey_confirmed`, `journey_started`, `eta_extended`, `destination_changed`, `escalation_contact_changed`, `route_change_reported`, `checkins_paused`, `checkin_confirmed_safe`, `checkin_missed`, `help_requested`, `escalated`, `journey_completed`, `journey_cancelled`, `change_reverted` |
| provenance | enum | `user_confirmed`, `system_generated`, `user_reported`, `estimated_or_unavailable` (the four categories the incident timeline must keep apart) |
| actor | enum | `traveller_web`, `traveller_voice_web`, `traveller_voice_call`, `system`, `calling_service` |
| summary | text | one human sentence, used later for the spoken timeline |
| data | jsonb | before/after values, call_sid, etc. |
| journey_version | int | version after this event |

**journey_changes** (proposed and applied mid-journey changes, so they can be confirmed and undone)
`id`, `journey_id`, `status` (`proposed`,`applied`,`rejected`,`reverted`,`expired`), `source` (`form`,`voice_web`,`voice_call`), `change` jsonb (a `JourneyChangeSet`, §5.3), `requires_confirmation` bool, `base_version`, `applied_version null`, `proposed_at`, `resolved_at`, `utterance` text null.

**check_ins** (the schedule; the calling service consumes it)
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| journey_id | uuid fk | |
| seq | int | 1..checkin_count |
| due_at | timestamptz | |
| status | enum | `pending`, `claimed`, `in_progress`, `confirmed_safe`, `help_requested`, `no_answer`, `unreachable`, `failed`, `uncertain`, `skipped`, `superseded` |
| attempt | int | 0 = first try; retries increment (calling service owns retry timing) |
| claimed_by / claimed_at / lease_expires_at | | for safe pickup by the calling service |
| outcome_at | timestamptz null | |
| call_sid | text null | |
| outcome_detail | jsonb null | transcript snippet, AMD result, etc. |

`superseded` marks check-ins replaced when the schedule is recomputed. The outcome enum mirrors ideation §12 and must stay distinct: never merge `no_answer`, `unreachable`, `failed` and `uncertain`.

**outbox_events** (for notifying the calling service later): `id`, `topic` (`journey.updated`, `journey.cancelled`, `checkins.rescheduled`, `sos.requested`), `payload`, `created_at`, `delivered_at`. Written in the same transaction as the change. A webhook dispatcher is optional in this build; polling works without it.

### 4.2 Journey state machine

```
draft ──confirm──▶ scheduled ──start_at reached──▶ active ──"I'm home"/complete──▶ completed
  │                    │                              │
  └──discard           └──cancel──▶ cancelled ◀──cancel┤
                                                       └──escalate (calling service)──▶ escalated
                                                                     │
                                                       complete / cancel by traveller ▼
                                                                  completed / cancelled
```

- `draft`: created by the form preview or by voice; invisible on the dashboard except as "draft in progress"; auto-expires after 30 minutes.
- `confirm` validates the journey (§9) and generates `check_ins`. If `start_at <= now`, it goes straight to `active`.
- A periodic task in this service (every 30 s; Postgres-backed, no in-memory timers) moves `scheduled` → `active` when `start_at` passes, and expires drafts and stale proposals.
- `escalated` is set only by the calling service through the internal API. The traveller can still complete or cancel an escalated journey; the event log keeps the escalation.
- Only one journey per user may be `active` at a time. A second confirm while one is active returns `409` with a clear message.
- Every transition writes a `journey_events` row and bumps `version` in the same transaction.

### 4.3 Check-in schedule rules

- On confirm: `due_at[i] = start_at + i * checkin_interval_min` for `i = 1..checkin_count`, capped so no check-in is later than `expected_arrival_at + checkin_interval_min`.
- On ETA extension: keep confirmed and in-flight check-ins; mark future `pending` ones `superseded`; regenerate the remaining count over the new window. Write `checkins.rescheduled` to the outbox.
- "Don't call me for the next N minutes": `superseded` any `pending` check-in due inside the window and move it to the window end (one check-in, not several stacked). Requires the window to end before `expected_arrival_at` + 60 min.
- Complete or cancel: all `pending`/`claimed` check-ins become `skipped`.
- Retries are not in this schedule; the calling service handles them using `retry_attempts` and `retry_gap_min` from the journey.

---

## 5. Domain contracts

### 5.1 `JourneyDraft` (shared by form and voice)

```python
class JourneyDraft(BaseModel):
    origin_label: str | None
    destination_label: str | None
    start_at: datetime | None            # None = "now"
    expected_duration_min: int | None    # 5..720
    expected_arrival_at: datetime | None # one of the two is required
    checkin_interval_min: int | None     # 5..120
    checkin_count: int | None            # 1..12
    retry_attempts: int | None           # 0..5
    escalation_contact_id: UUID | None
    share_location: bool | None
    travel_mode: TravelMode | None       # optional, ask once at most
    instructions: str | None
```

`missing_fields(draft, defaults)` returns which required fields are still empty after applying defaults. Voice uses it to decide what to ask. The form uses it to highlight fields.

Required to confirm: `origin_label`, `destination_label`, one of duration/arrival, `checkin_interval_min`, `checkin_count`, `retry_attempts`, and `escalation_contact_id` (warn and block if the user has no contacts; see §9).

Defaults fill in interval, count, retries and contact **only if the traveller didn't say them**. On voice, any value taken from defaults is read back as "using your usual …" so the traveller hears it.

### 5.2 Journey creation API (domain)

```python
create_draft(user, draft: JourneyDraft, via) -> Journey           # status=draft
update_draft(user, journey_id, patch: JourneyDraft, base_version) -> Journey
confirm_journey(user, journey_id, base_version) -> Journey         # draft→scheduled/active
cancel_journey(user, journey_id, reason) -> Journey
complete_journey(user, journey_id, actor) -> Journey
```

### 5.3 `JourneyChangeSet` (mid-journey changes)

One sentence can produce several changes, so a change set is a list:

```python
class JourneyChange(BaseModel):
    type: Literal[
        "extend_eta",            # minutes: int
        "set_arrival",           # arrival_at: datetime
        "change_destination",    # destination_label: str
        "set_escalation_contact",# contact_id: UUID
        "report_route_change",   # note: str      (record only, never escalates)
        "report_travel_mode",    # travel_mode, note
        "pause_checkins",        # minutes: int
        "set_checkin_interval",  # minutes: int
        "complete_journey",
        "cancel_journey",
    ]
    params: dict

class JourneyChangeSet(BaseModel):
    changes: list[JourneyChange]
    utterance: str | None        # original words, for the log
```

```python
propose_changes(user, journey_id, cs, source, base_version) -> JourneyChangeProposal
apply_proposal(user, proposal_id) -> Journey
reject_proposal(user, proposal_id)
revert_last_change(user, journey_id) -> Journey   # undo the most recent applied proposal
```

Confirmation policy (ideation §8):
| change type | needs explicit confirmation? |
|---|---|
| `extend_eta`, `set_arrival`, `report_route_change`, `report_travel_mode` | No: apply immediately and read back. Still undoable |
| `change_destination`, `pause_checkins`, `set_checkin_interval` | Yes |
| `set_escalation_contact` | Yes, always |
| any change to `share_location` | Yes, always |
| `complete_journey`, `cancel_journey` | Yes ("Just to confirm, you've arrived and I should stop checking in?") |

If a change set mixes both kinds, apply the no-confirm parts immediately and hold the rest as one proposal, so "Give me 20 more minutes, and if I don't answer call my sister" extends the ETA now and asks to confirm the sister. Proposals expire after 5 minutes.

A travel mode change ("I'm getting off the metro and taking an auto") is `report_travel_mode`. It never completes the journey and never starts a new one.

The **same functions** are called by the web form, the web voice agent, and (later) the calling service's in-call agent via the internal API.

---

## 6. Public REST API (`/api/v1`)

All responses JSON. Errors use RFC 9457 problem details. Mutating journey endpoints take `If-Match: <version>` (or `base_version` in the body) and return `409` on a mismatch with the current journey in the body.

**Auth**
- `POST /auth/sign-up` `{email, password, display_name}`
- `POST /auth/sign-in` `{email, password}` → sets cookies
- `POST /auth/refresh` → rotates refresh token
- `POST /auth/sign-out`
- `GET /auth/me`

**Profile and defaults**
- `GET /me/profile`, `PATCH /me/profile`
- `GET /me/journey-defaults`, `PUT /me/journey-defaults`

**Contacts**
- `GET /contacts`, `POST /contacts`, `PATCH /contacts/{id}`, `DELETE /contacts/{id}` (soft delete; blocked with `409` if it's the escalation contact of a scheduled or active journey, unless `?reassign_to=` is given)

**Journeys**
- `GET /journeys?status=active,scheduled|history&cursor=` (dashboard; history pages by `created_at desc`)
- `GET /journeys/active` (null if none) with `next_checkin_at`
- `POST /journeys/drafts` `JourneyDraft` → draft with `missing_fields`
- `PATCH /journeys/{id}/draft`
- `POST /journeys/{id}/confirm`
- `DELETE /journeys/{id}/draft` (discard)
- `GET /journeys/{id}` (journey, check-ins, events, open proposal)
- `POST /journeys/{id}/changes` `JourneyChangeSet` → `{applied_now: [...], proposal: {...}|null, journey}`
- `POST /journeys/{id}/proposals/{pid}/apply`, `.../reject`
- `POST /journeys/{id}/revert-last-change`
- `POST /journeys/{id}/cancel`
- `POST /journeys/{id}/complete`
- `POST /journeys/{id}/sos` → writes `help_requested` event and `sos.requested` outbox row; returns honest copy: "Your SOS has been recorded. Calling and messaging your contact arrives in a later version." (iteration 3 replaces this)
- `GET /journeys/{id}/stream` Server-Sent Events: pushes journey changes, so the dashboard updates when voice (or later a phone call) changes the journey

**Voice**
- `POST /voice/sessions` `{purpose: "create_journey"|"modify_journey", journey_id?}` → `{ws_url, token, expires_at}`

**Health**
- `GET /healthz`, `GET /readyz` (DB reachable)

---

## 7. Internal API for the calling service (`/internal/v1`)

Authenticated with a service bearer token (`INTERNAL_API_TOKEN`, rotate-able; two accepted at once). Not exposed via CORS. Document it in `docs/INTERNAL_API.md` with request/response examples, because the calling service is built separately.

The calling service **reads journeys and writes outcomes back**. It never edits journey fields directly.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/checkins/due?before=<ts>&limit=50` | Pending check-ins due now, on `active` journeys only |
| `POST` | `/checkins/{id}/claim` `{worker_id, lease_sec}` | Atomic claim (`SELECT … FOR UPDATE SKIP LOCKED`); `409` if taken. Lease expiry returns it to `pending` |
| `POST` | `/checkins/{id}/started` `{call_sid}` | → `in_progress` |
| `POST` | `/checkins/{id}/outcome` `{status, attempt, call_sid, detail, occurred_at}` | Writes outcome + event. Idempotent on `(id, attempt, status)` |
| `GET` | `/journeys/{id}/call-context` | Everything the in-call agent needs: traveller name and language, origin, destination, ETA, last confirmed check-in, escalation contact (name, phone, relationship, consent_status), retry policy, travel mode, recent events, `version` |
| `POST` | `/journeys/{id}/changes` | Same `JourneyChangeSet` and same domain function as the web; `source="voice_call"`. Returns applied and proposed parts |
| `POST` | `/journeys/{id}/proposals/{pid}/apply` | Traveller confirmed on the call |
| `POST` | `/journeys/{id}/escalate` `{reason: "missed_checkins"|"sos", detail}` | → `escalated` + event |
| `POST` | `/journeys/{id}/events` `{kind, provenance, summary, data}` | Append notes such as `contact_sms_sent`, `contact_called` |
| `POST` | `/journeys/{id}/sos` | Voice SOS on a call |
| `GET` | `/outbox?after=<id>` | Pull `journey.updated`, `checkins.rescheduled`, `journey.cancelled`, `sos.requested` (so a call for a cancelled journey is never placed) |

Rules:
- Before placing a call, the calling service re-reads `call-context` and skips if the journey is no longer `active` or the check-in was `superseded`.
- Outcome writes after a journey is completed or cancelled are stored on the check-in but don't change journey status.
- Every internal call writes `actor="calling_service"` on its events.

---

## 8. Voice journey creation (browser)

### 8.1 User flow

1. On **New journey**, the traveller taps **Speak instead**. The page calls `POST /voice/sessions` and connects the Pipecat client over websocket with the token.
2. The bot greets briefly: "Where are you heading, and when do you expect to get there?"
3. The traveller speaks naturally, for example: *"I'm going from my office to home. It usually takes 45 minutes. Call me every 15 minutes. If I don't respond after two attempts, notify my sister and share my last known location."*
4. As the LLM calls tools, the **DraftJourneyCard** on screen fills in live (fields highlight as they change). Live transcript shows below it.
5. The bot asks only for what's missing, one question at a time. In the example, it asks for the number of calls (or offers the default: "Your usual is 3 calls. Keep that?").
6. The bot reads back a short summary and says: "Tap **Start journey** to confirm, or tell me what to change."
7. The traveller taps **Start journey** (or says "yes, start it", which highlights the button and asks them to tap; a spoken yes alone does **not** confirm). The page calls `POST /journeys/{id}/confirm`.
8. The bot says: "Your journey is active. First check-in at 10:15 PM." and the session ends.

Mid-journey (on the active journey page, **Speak a change**): same transport, `purpose="modify_journey"`, the agent uses `propose_journey_changes`; immediate changes appear on the card at once, proposals appear with **Confirm** / **Reject** buttons.

### 8.2 Pipeline settings

- Transport: `FastAPIWebsocketTransport` with `ProtobufFrameSerializer`, VAD (Silero), Pipecat's smart turn detection if available in the installed version. Browser audio 16 kHz.
- LLM: `OpenAILLMService(model="gpt-6-luna", params=OpenAILLMService.InputParams(extra={"reasoning_effort": "none"}, temperature=...))`.
  - **Function calling on Chat Completions only works with `reasoning_effort="none"`** for `gpt-6-luna`. Set it explicitly; verify it reaches the request (Pipecat merges `extra` into request params). Add a test that fails if it's missing.
  - `gpt-6-luna` has **no Realtime API support**, so this stays a cascaded pipeline. Don't add a speech-to-speech path.
  - Keep the system prompt and tool schemas as a **stable prefix** (no timestamps or user data in the first block) so prompt caching works. Put per-session context (today's date and time in the user's timezone, contact list, defaults) in a second system message.
- STT/TTS: built by `voice/services.py` from `STT_PROVIDER` / `TTS_PROVIDER` env vars (`sarvam`, `assemblyai`, `smallest`, `elevenlabs`). Language from the user's `preferred_language`. For Sarvam STT use `mode="codemix"` for Hinglish; for Sarvam TTS set `model="bulbul:v4-flash"` explicitly.
- Idle timeout: end the session after 90 s of silence or 10 min total. Discarding the session leaves the draft in place so the form can finish it.
- One pipeline per websocket. Clean up on disconnect.

### 8.3 Tools (handlers call `app/domain`, never the DB directly)

All handlers are scoped to the authenticated user from the voice token. The LLM never sees or supplies a `user_id`.

| Tool | Args | Does |
|---|---|---|
| `get_traveller_context` | none | Returns name, timezone, current local time, defaults, contacts (name, relationship, aliases, id), active journey summary |
| `update_journey_draft` | any subset of `JourneyDraft` fields; contact by `contact_ref` (spoken name or relationship) | Resolves `contact_ref` to an id (exact name, relationship, alias; fuzzy match only above a threshold, otherwise returns candidates). Calls `update_draft`. Returns the draft plus `missing_fields` and `defaults_applied` |
| `resolve_time` | `phrase` ("in 20 minutes", "by 10:30") | Deterministic parsing in the user's timezone (`dateparser`), returns ISO time. The LLM must use this rather than compute times itself |
| `request_on_screen_confirmation` | none | Sends `confirm_requested` to the UI so the **Start journey** button pulses. Doesn't confirm |
| `propose_journey_changes` | `JourneyChangeSet` (contact by `contact_ref`) | Calls `propose_changes`; returns what was applied now and what awaits confirmation |
| `revert_last_change` | none | Undo |
| `request_sos` | `note` | Calls the SOS endpoint logic; bot responds with the honest copy from §6 and tells the user to call local emergency services (112 in India) if in immediate danger |

After every successful tool call, the handler pushes an RTVI server message (`RTVIServerMessageFrame`) such as `{"type": "draft_updated", "journey": {...}}`, `{"type": "proposal_created", ...}`, `{"type": "confirm_requested"}`. The browser updates the card from these messages, and on reconnect re-fetches the journey over REST (REST is the source of truth; messages are hints).

### 8.4 System prompt rules (put in `voice/prompts.py`)

- You help the traveller set up or change a NightShift journey. Be short: one or two sentences per turn.
- Scheduled check-in calls and retry attempts are different things. "Call me every 15 minutes" is the interval. "If I don't respond after two attempts" is retries. Never mix them up. If the count of scheduled calls wasn't said, ask or offer the default.
- Ask for missing details one at a time. Never guess a destination, a time or a contact.
- Always use `resolve_time` for times.
- If the named contact can't be matched, say so and list the saved contacts by name.
- The journey only starts when the traveller taps Start journey on screen. Never say it has started before the confirm event arrives.
- A route change, a different cab, or a travel mode change is recorded; it is not a sign of danger, and it doesn't end the journey.
- Only "I'm home", "I've arrived" or similar ends a journey, and only after confirmation.
- If the traveller says they're in danger, call `request_sos` immediately, tell them to call local emergency services if they can, and never claim help has been dispatched.
- Reply in the traveller's language (English, Hindi or Hinglish as spoken).

### 8.5 Langfuse

- `setup_tracing(...)` with an `OTLPSpanExporter` pointed at Langfuse (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`) at app startup.
- `PipelineTask(..., enable_tracing=True, enable_metrics=True)` with conversation id = voice session id.
- Trace attributes: `user_id` (internal UUID only, never email or phone), `journey_id`, `call_type="web_create_journey"|"web_modify_journey"`, `stt_provider`, `tts_provider`, `language`.
- Don't send phone numbers to Langfuse. Mask E.164 numbers in tool results that get traced.

---

## 9. Safety and product rules (must be enforced in `app/domain`)

1. Scheduled check-ins (`checkin_count`, `checkin_interval_min`) and retries (`retry_attempts`) are separate fields everywhere: form, API, voice, DB.
2. Per-journey settings are copied onto the journey at creation. Changing defaults never changes an existing journey.
3. A journey can't be confirmed without an escalation contact. If the user has no contacts, the form and the bot say so and offer to add one. (From iteration 4 this becomes "no **accepted** contact"; write the check as `is_escalation_eligible(contact)` which returns `True` while `consent_status` is `NULL`, so iteration 4 only changes that function.)
4. All changes apply to the same journey; nothing silently creates a new one.
5. Contact and location-sharing changes always need explicit confirmation. Any applied change can be reverted.
6. A route change, a missed call, a GPS deviation or a still phone is never treated as proof of danger. Only the calling service can set `escalated`, and only through the internal API.
7. Never tell the user emergency services or a human have been contacted unless a real integration confirms it.
8. Location is never shown as confirmed when it's unavailable (`estimated_or_unavailable` provenance).
9. A user can only read or change their own journeys and contacts. Every query is scoped by `user_id`; add tests for cross-user access returning `404`.
10. Only one `active` journey per user.

---

## 10. Testing

- **Backend unit tests** (`pytest`, `pytest-asyncio`): state machine transitions (every allowed and disallowed edge), schedule generation and recompute, change-set confirmation policy, revert, optimistic concurrency (`409`), contact resolution, `missing_fields`, cross-user isolation.
- **API tests** against a real Postgres (testcontainers or the compose DB), with Alembic migrations applied.
- **Internal API tests:** claim is atomic under concurrency (two workers, one wins), idempotent outcomes, no due check-ins returned for cancelled journeys.
- **Voice tool tests:** call each tool handler directly with fake sessions; assert DB effects and the RTVI messages emitted.
- **LLM eval script** (`web-service/evals/journey_nlu.py`, not in CI by default): runs the utterances below through `gpt-6-luna` with the real prompt and tools, asserts the tool calls. Logs to Langfuse.
  - "I'm going from my office to home. It usually takes 45 minutes. Call me every 15 minutes. If I don't respond after two attempts, notify my sister and share my last known location." → interval 15, retries 2, contact sister, duration 45, count missing.
  - "I'm travelling home. It will take around 40 minutes. Call me every 10 minutes."
  - "My cab is taking a different road. Give me 20 more minutes, and if I don't answer, call my sister." → `report_route_change`, `extend_eta 20` applied now, `set_escalation_contact` proposed.
  - "I'm running 20 minutes late." · "I'm changing my destination to my friend's house." · "Don't call me for the next 15 minutes." · "I'm taking a different cab." · "If I don't answer, call my sister first." · "I'm getting off the metro and taking an auto from here." (must not complete) · "I'm home. You can stop tracking." · "I need help right now."
  - Add Hindi and Hinglish versions of at least five of these.
- **Frontend:** Playwright happy paths (sign-up → contact → form journey → dashboard shows active; modify ETA; cancel). Voice is tested manually plus the tool tests above.
- CI (GitHub Actions): lint (`ruff`, `mypy` on `app/domain`), backend tests, `pnpm lint`, `pnpm typecheck`, Playwright against the compose stack.

---

## 11. Build order and acceptance criteria

Build and demo each milestone before the next.

### M0. Skeleton
- Monorepo layout, `docker-compose.yml` with Postgres 17, FastAPI app with `/healthz`, Alembic, Next.js app, `.env.example`, README, CI running.
- **Done when:** `docker compose up -d && cd web-service && uv run alembic upgrade head && uv run fastapi dev` and `cd web && pnpm dev` both run, and CI is green.

### M1. Sign-in and profile
- `AuthProvider` + first-party auth (or the chosen provider), sign-up, sign-in, sign-out, refresh, `me`, CSRF, rate limiting. Profile page with phone (E.164 validation), timezone (auto-detected), language, location-sharing choice, notification channels, escalation preference.
- **Done when:** a new user can sign up, sign out, sign back in, and edit their profile; an invalid phone is rejected with a clear message; protected pages redirect to sign-in; auth tests pass.

### M2. Emergency contacts
- Contacts CRUD with relationship and aliases, soft delete, delete protection for contacts used by scheduled or active journeys. `consent_status` column present and `NULL`.
- **Done when:** a user can add "Priya, sister, +91…", edit it, delete another contact, and cannot see another user's contacts (test).

### M3. Journey form
- Default journey preferences page. Typed journey form prefilled from defaults, with separate fields for interval, number of calls and retries. Review screen showing the computed check-in times in the user's timezone. Confirm → scheduled or active. Journey detail page with check-ins and the event log. Cancel, complete. Mid-journey change form (extend ETA, change destination, change contact, pause check-ins) going through `POST /journeys/{id}/changes` with the confirmation policy and undo. Background task for `scheduled → active` and draft expiry.
- **Done when:** "Office → Home, 60 min, 3 calls every 15 min, 2 retries, sister" produces check-ins at +15, +30, +45; extending by 20 min reschedules the remaining check-ins; changing the contact needs a confirm; undo restores the previous state; every step appears in the event log with the right provenance; a second active journey is refused.

### M4. Dashboard
- Dashboard with the active journey card (destination, ETA, next check-in, contact, quick actions: extend 10/20 min, I'm home, cancel, SOS), upcoming journeys, history with outcomes. Live updates via SSE.
- **Done when:** a change made through the API in another tab shows on the dashboard within 2 seconds without a reload; statuses scheduled, active, completed, escalated (set via the internal API in a test) and cancelled all render distinctly. A friend can go from sign-up to an active journey in about two minutes.

### M5. Internal API for the calling service
- All `/internal/v1` routes, service token auth, claim with leases, idempotent outcomes, outbox, `docs/INTERNAL_API.md`. A tiny `scripts/fake_calling_service.py` that polls due check-ins, claims them, and posts random outcomes, for local testing.
- **Done when:** running the fake caller against an active journey records outcomes on schedule, an `escalate` call shows the journey as escalated on the dashboard, and cancelling a journey stops the fake caller from claiming its check-ins.

### M6. Voice journey creation and mid-journey voice changes
- `/voice/sessions`, `/ws/voice`, Pipecat pipeline, provider factories, tools, RTVI UI messages, `VoicePanel` + `DraftJourneyCard`, on-screen confirm, voice changes on the active journey page, Langfuse tracing.
- **Done when:**
  - Saying the office-to-home sentence fills the card live, the bot asks only for the number of calls, the journey starts only after tapping **Start journey**, and the resulting journey is identical in shape to a form-created one (`created_via="voice_web"` aside).
  - Saying "My cab is taking a different road. Give me 20 more minutes, and if I don't answer, call my sister." on an active journey extends the ETA at once, logs the route change as `user_reported`, and shows a pending contact change with Confirm/Reject.
  - "I'm getting off the metro and taking an auto" keeps the journey active.
  - "I need help" triggers the SOS path with honest wording.
  - Each session appears in Langfuse as one trace with STT, LLM and TTS spans and TTFB metrics, tagged with `journey_id` and `call_type`.
  - Switching `STT_PROVIDER`/`TTS_PROVIDER` between at least two providers works without code changes.
  - The eval script passes on the English utterances in §10.

---

## 12. Configuration (`.env.example`)

```
# Core
APP_ENV=local
DATABASE_URL=postgresql+asyncpg://nightshift:nightshift@localhost:5432/nightshift
WEB_ORIGIN=http://localhost:3000
PUBLIC_WS_BASE=ws://localhost:8000

# Auth
AUTH_PROVIDER=local            # local | supabase | clerk
JWT_SECRET=change-me
ACCESS_TOKEN_TTL_MIN=15
REFRESH_TOKEN_TTL_DAYS=30
SUPABASE_JWKS_URL=
CLERK_JWKS_URL=

# Internal API
INTERNAL_API_TOKENS=dev-token-1,dev-token-2

# LLM
OPENAI_API_KEY=
OPENAI_MODEL=gpt-6-luna
OPENAI_REASONING_EFFORT=none   # required for tool calling on Chat Completions

# Speech
STT_PROVIDER=sarvam            # sarvam | assemblyai | smallest | elevenlabs
TTS_PROVIDER=sarvam
SARVAM_API_KEY=
ASSEMBLYAI_API_KEY=
SMALLEST_API_KEY=
ELEVENLABS_API_KEY=
ELEVENLABS_VOICE_ID=

# Observability
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_HOST=https://cloud.langfuse.com
```

---

## 13. Deployment notes

- Backend on **Render**, paid instance (free instances sleep, which would break scheduled work). Websockets are supported with no fixed time limit. On deploy, Render gives 30 s of graceful shutdown (extendable to 300 s): in the lifespan shutdown hook, stop accepting new voice sessions and let open ones finish.
- Frontend on **Vercel**. Don't host the voice websocket on Vercel: its websocket connections close at the function's max duration.
- Run the periodic task (`scheduled → active`, draft and proposal expiry) as a Render background worker, or in-process with a Postgres advisory lock so only one instance runs it.
- Set CORS to `WEB_ORIGIN` only, with credentials. Cookies `Secure` in production. If frontend and backend are on different domains, put the API behind a subdomain of the web domain (e.g. `api.nightshift.app`) so `SameSite=Lax` cookies work.

---

## 14. Open decisions (recommendations included)

| Decision | Recommendation | Revisit when |
|---|---|---|
| Auth method | First-party FastAPI auth (email + password), `AuthProvider` interface; Supabase Auth or Clerk as the swap-in | If you want social login or phone OTP quickly |
| Database host | Supabase or Neon Postgres | Pick Supabase if you pick Supabase Auth |
| Frontend | Next.js on Vercel | |
| Default STT/TTS | Sarvam for Hindi/Hinglish; ElevenLabs or Smallest AI for English TTS after the bake-off | After the iteration 1 bake-off results |
| Dialog framework | Plain LLM + tools now; Pipecat Flows if the create/modify flows grow states | If prompts start carrying flow logic |
| Calling-service integration | Polling `/internal/v1/checkins/due` + outbox pull | Add webhooks if polling latency matters |
