# NightShift web app backend: status audit

**Date:** 20 Dec 2026
**Scope:** `web-service/` in the NightShift repo (commit `2026f5f`, clean working tree), compared with `docs/NightShift-WebApp-Build-Spec.md` (v1, 12 Dec 2026) and `NightShift-Microservice-Split.md` (the voice service split). This is a read-only audit: no code was changed.

**Legend:** ✅ done · 🟡 partial · ❌ missing · ⚪ intentionally different (recorded in `docs/DECISIONS.md`)

## 1. Headline

The web app backend covers the build spec (M0 to M6) almost completely. Every spec table, the domain layer, the state machine, versioning, the confirmation and undo policy, schedule recompute, auth, the voice agent, the SSE stream and every `/internal/v1` route exist and are tested. **77 tests pass**, `ruff` is clean and `mypy app/domain app/observability.py` is clean (run against Postgres 16 in a sandbox copy).

What's left is mostly the **voice service split**, which the spec only hinted at: the `checkin.due` scheduler, the outbox relay to Redis Streams, the stream event schema, `Idempotency-Key` handling, and a crash-safe retry path. Those block the voice service. Beyond that there are a few smaller correctness gaps (SOS on a finished journey, non-idempotent escalate, stuck `in_progress` calls) and a schema-change risk because there are no migrations.

## 2. Test run

```
cd web-service && uv sync --locked
TEST_DATABASE_URL=postgresql://nightshift:nightshift@localhost:5432/nightshift_test uv run pytest -q
77 passed in 8.00s
uv run ruff check .                          All checks passed!
uv run mypy app/domain app/observability.py  Success: no issues found in 10 source files
```

Run on a copy of the backend in a cloud sandbox with Postgres 16 (CI uses 17). The repo's `.env` has no `TEST_DATABASE_URL`, so tests use the local `nightshift_test` default. The web Playwright suite and the LLM eval (`evals/journey_nlu.py`, needs an OpenAI key) were not run.

## 3. Area by area

### 3.1 Data model (`app/models.py`)

| Table | Status | Notes |
|---|---|---|
| `users` | ✅ | All spec columns. ⚪ `email` is lower-cased `text`, not `citext` (DECISIONS). |
| `auth_sessions` | ✅ | `refresh_token_hash` unique. |
| `voice_session_tokens` | ✅ | Hashed, single use, 60 s. |
| `emergency_contacts` | ✅ | Soft delete, partial unique `(user_id, phone_e164)` among live rows, `consent_status` NULL. |
| `journey_defaults` | ✅ | |
| `journeys` | ✅ | `confirmed_journey_complete` check constraint, partial unique index for one active journey per user. ⚪ ids are uuid4. |
| `journey_events` | ✅ | Append-only; `provenance` and `actor` enums kept apart. |
| `journey_changes` | ✅ | Plus an extra `before` snapshot column used for undo. |
| `check_ins` | ✅ | All eleven statuses, distinct outcome values, lease columns, index on `(status, due_at)`. |
| `outbox_events` | 🟡 | Table exists with a bigserial cursor. No unique `(check_in_id, attempt)` key for `checkin.due` (split §4.4), and `delivered_at` is never set because nothing relays. |
| `idempotency_keys` | ❌ | Proposed in split §4.9; not built. |

### 3.2 Migrations

⚪/🟡 **No Alembic.** `db.create_tables()` runs `metadata.create_all` at startup (`app/db.py:22`). DECISIONS records this as the product owner's instruction. It creates only what's missing and never alters a table, so every change below that touches an existing table (outbox columns, a new unique index, any check-in column) needs a manual `ALTER` on Neon. The split doc (§4.9) assumes "Alembic migrations live only in the web app repo". **Recommend** adding Alembic (or at least versioned SQL files) before the voice-service schema changes land.

### 3.3 Domain layer (`app/domain/`)

| Item | Status | Where |
|---|---|---|
| `create_draft`, `update_draft`, `discard_draft`, `confirm_journey`, `cancel_journey`, `complete_journey` | ✅ | `journeys.py` |
| State machine with every edge, `escalated → completed/cancelled` | ✅ | `journeys.py:34` `TRANSITIONS`, tested in `test_rules.py::test_state_machine_edges` |
| Version +1 and an event on every transition, same transaction | ✅ | `events.py` `touch()` + `record()` |
| Optimistic concurrency, 409 with the current journey | ✅ | `check_version`, `main.py` `version_conflict` handler |
| One active journey (app check and DB index) | ✅ | `_ensure_no_active`, `_flush_one_active` |
| `missing_fields`, `defaults_applied`, check-in preview | ✅ | `journeys.py` |
| `is_escalation_eligible(contact)` single gate | ✅ | `contacts.py` |
| `propose_changes`, `apply_proposal`, `reject_proposal`, `revert_last_change` with the §5.3 confirmation policy | ✅ | `changes.py`, `nlu_types.APPLY_IMMEDIATELY` |
| Proposal 5 min TTL, draft 30 min TTL | ✅ | `changes.expire_proposals`, `journeys.expire_drafts` (worker) |
| `escalate()` only via the internal API | ✅ | `journeys.py` `escalate` |
| SOS records only, honest copy | ✅ | `journeys.request_sos`, `SOS_MESSAGE` |
| Contact removal blocked or reassigned | ✅ | `journeys.remove_contact` |

Gaps found while reading:

- 🟡 **SOS has no status check** (`journeys.py` `request_sos`). SOS on a draft, completed or cancelled journey still writes `sos.requested`. Once the voice service escalates on that topic, a finished journey could trigger contact alerts. Limit it to open journeys (or decide the behaviour explicitly).
- 🟡 **`escalate` isn't idempotent.** A second `/escalate` on an escalated journey returns 409 from `_transition`. A voice service retrying a timed-out request will see an error. Return 200 for a repeat with the same reason.
- 🟡 `sos.requested` doesn't bump `version`, and its outbox payload has no `version`, so consumers can't order it against `journey.updated`.

### 3.4 Check-in schedule (`app/domain/schedule.py`)

✅ Pure functions: `plan_initial` (with the `arrival + interval` cap), `recompute` (keeps resolved, in-flight and overdue rows, supersedes future pending rows, regenerates the remaining count), `pause` (collapses into one row at the window end, limit `arrival + 60 min`), `skip_remaining` (pending and claimed become skipped). `checkins.rescheduled` goes to the outbox on every schedule change, including undo. Tested in `test_rules.py` and the M3 acceptance test.

⚪ After an ETA or interval change the cadence restarts from "now" rather than the old grid (DECISIONS).

### 3.5 REST routes (`/api/v1`)

| Group | Status | Notes |
|---|---|---|
| Auth: sign-up, sign-in, refresh, sign-out, me | ✅ | `api/account.py` |
| Profile and defaults | ✅ | |
| Contacts CRUD, soft delete, `?reassign_to=` | ✅ | `api/contacts.py` |
| Journeys list (status filter, `history`, cursor), `active`, drafts, confirm, detail, changes, proposals apply/reject, revert, cancel, complete, SOS | ✅ | `api/journeys.py` |
| `If-Match` / `base_version` | 🟡 | Accepted on draft patch, confirm and changes. Not on cancel, complete, revert or proposal apply (spec §6 says all mutating journey endpoints). Low risk, since those are idempotent-ish. |
| `/voice/sessions` | ✅ | `api/voice.py` |
| `/healthz`, `/readyz` | ✅ | `main.py` |
| RFC 9457 problem details | ✅ | `errors.py` |

### 3.6 Auth (`app/auth.py`)

| Item | Status |
|---|---|
| Argon2id via `pwdlib` | ✅ |
| 15 min access JWT (HS256), 30 day rotating refresh token stored hashed | ✅ |
| HttpOnly, SameSite=Lax cookies, Secure outside local | ✅ |
| CSRF double submit (`ns_csrf` cookie + `X-CSRF-Token`) on cookie-authenticated writes | ✅ |
| Rate limit on sign-in (per IP and email) and sign-up (per IP) | 🟡 in memory, per instance (DECISIONS) |
| Constant-time miss (dummy hash) | ✅ |
| `AuthProvider` interface | ⚪ not built, by decision |
| Refresh-token reuse detection (revoke the session if an old token is replayed) | ❌ not in spec, worth adding |
| Default secrets refused outside `local` | ✅ `config.py` validator |

### 3.7 Web voice agent (`app/voice/`)

✅ One-time 60 s token, `/ws/voice` with `FastAPIWebsocketTransport` + `ProtobufFrameSerializer` at 16 kHz, Silero VAD, provider factories for STT/TTS by env (Sarvam `codemix`, `bulbul:v4-flash` explicit), `gpt-6-luna` with `reasoning_effort="none"` (tested), stable system prompt plus a per-session context message, 90 s idle and 10 min max, draining on shutdown. All seven tools exist (`get_traveller_context`, `update_journey_draft`, `resolve_time`, `request_on_screen_confirmation`, `propose_journey_changes`, `revert_last_change`, `request_sos`), call `app/domain`, and push RTVI messages (`draft_updated`, `confirm_requested`, `journey_updated`, `proposal_created`, `sos_recorded`). A spoken yes doesn't confirm; the page's `journey_confirmed` message is checked against the DB. Langfuse tracing with phone masking at export.

Minor: Pipecat smart turn detection isn't wired (spec says "if available"). ⚪ replies in the profile language rather than the spoken one (DECISIONS).

### 3.8 SSE stream

⚪/✅ One stream per user at `GET /api/v1/journeys/stream`, not per journey (`/journeys/{id}/stream` doesn't exist). It polls the DB every second and sends `{"changed": true}`; clients re-fetch over REST. Recorded in DECISIONS.

🟡 The poll signal is `max(journeys.updated_at)`, the journey count and `max(journey_events.created_at)`. Claim and `started` change only `check_ins`, so the dashboard won't see "call in progress" until an outcome event lands. Polling one query per open dashboard per second will need `LISTEN/NOTIFY` at scale. No test covers the stream.

### 3.9 Internal API (`/internal/v1`, `app/api/internal.py`, `app/domain/checkins.py`)

| Route | Status | Notes |
|---|---|---|
| Bearer auth, two tokens, constant-time compare, no CORS | ✅ | `service_auth` |
| `GET /checkins/due` | ✅ | Pending rows on active journeys only. Doesn't return retry-eligible rows (see 4.5). |
| `POST /checkins/{id}/claim` | ✅ | `FOR UPDATE SKIP LOCKED`, 409 if taken or journey not active, lease 10 to 900 s. Concurrency tested. |
| Lease expiry | 🟡 | Worker returns expired `claimed` rows to `pending`. `in_progress` has no timeout, so a crashed call leaves the row stuck forever (split Q6). |
| `POST /checkins/{id}/started` | 🟡 | Only from `claimed` or `in_progress`. A retry (after `no_answer`) can't post `started`. |
| `POST /checkins/{id}/outcome` | 🟡 | Idempotent on `(id, attempt, status)` in code, not as a DB constraint. Accepts an outcome on a never-claimed `pending` row. On a journey that was completed while the row was `claimed`, the row is `skipped` and the outcome is refused with 409, which doesn't match spec §7 ("stored on the check-in"). |
| `GET /journeys/{id}/call-context` | ✅ | Name, language, timezone, phone, origin, destination, ETA, last confirmed check-in, contact with consent, retry policy, travel mode, check-ins, last 10 events, version. Small bug: on a draft (no contact) the `assert` gives a 500, not a 409. |
| `POST /journeys/{id}/changes`, `/proposals/{pid}/apply` | ✅ | Same domain functions, `source=voice_call`. |
| `POST /journeys/{id}/escalate` | 🟡 | Works; not idempotent (3.3). |
| `POST /journeys/{id}/events` | ✅ | `actor=calling_service`. |
| `POST /journeys/{id}/sos` | 🟡 | Works; no journey status check (3.3). |
| `GET /outbox?after=` | ✅ | Pull with bigserial cursor; the skipped-id caveat is documented. |
| `Idempotency-Key` header on writes | ❌ | Split §4.5, §5.10, Q10. |

### 3.10 Outbox

🟡 Rows are written in the same transaction as each change (`events.touch`, `events.outbox`). Topics: `journey.updated`, `journey.cancelled`, `checkins.rescheduled`, `sos.requested`. Missing for the split: `checkin.due`, a relay, `delivered_at` handling, and the shared payload shape (4.3).

### 3.11 Worker (`app/worker.py`)

✅ 30 s tick under `pg_try_advisory_xact_lock`: start due journeys (late starts restart the cadence), expire drafts and proposals, release expired leases. 🟡 It doesn't emit `checkin.due`, doesn't relay the outbox, and doesn't time out stuck `in_progress` rows.

### 3.12 Tests (`web-service/tests/`, 77 tests)

✅ State machine edges, schedule generation and recompute, pause, confirmation policy, mixed change sets, revert, 409 version conflict, contact resolution, `missing_fields`, cross-user 404, auth flow, CSRF, rate limit, phone validation, internal flow, atomic claim, lease expiry, cancelled journeys never called, escalate, voice tools, reasoning effort, provider switching, single-use voice token, Langfuse span export and masking.

Not covered: the SSE stream, outbox payload contents per topic, outcome on a completed or cancelled journey, retry `started`, SOS on a finished journey, concurrent confirm race (only the index backs it), and API tests against a migrated schema (there are no migrations).

### 3.13 `docs/INTERNAL_API.md`

✅ Covers auth, errors, the loop, every route with examples, outcome rules, outbox topics and the cursor caveat. 🟡 Says nothing about Redis Streams, `checkin.due`, the event schema or `Idempotency-Key`, and documents retries as "post the next outcome on the same check-in" with no claim or `started`, which leaves retries without lease protection.

## 4. What the voice service needs from the web app

| # | Need (split doc) | Status | Blocks voice service? |
|---|---|---|---|
| 4.1 | `checkin.due` outbox rows from the ticker, one per `(check_in_id, attempt)`, unique index | ❌ | **Yes.** It's the trigger in the Redis design. Polling `/checkins/due` works as a stopgap. |
| 4.2 | Outbox relay: `FOR UPDATE SKIP LOCKED`, `XADD` to `voice:sos` / `voice:checkins`, set `delivered_at`, single runner | ❌ (no Redis client, no `REDIS_URL` setting) | **Yes**, for the stream path. |
| 4.3 | Stream event schema §6.1 (`event_id`, `type`, `journey_id`, `check_in_id`, `version`, `occurred_at`, `attempt`) | 🟡 payloads carry `journey_id` (+ `version`, `status` on journey topics) only | **Yes.** Agree it before either side codes against it. |
| 4.4 | `Idempotency-Key` on internal writes + `idempotency_keys` table (24 h) | ❌ | Soft block. Outcome is already idempotent; `started`, `escalate`, `events`, `sos`, `changes` aren't. |
| 4.5 | Retry path that survives a voice-service crash (Q5): `/checkins/due` returns missed rows with `attempt < retry_attempts` and `outcome_at + retry_gap_min <= now`; claim and `started` allowed for retries | ❌ | **Yes**, for retries. Today a retry can't claim or post `started`, and a crash mid-retry loses it. |
| 4.6 | Stuck `in_progress` timeout (Q6), e.g. 15 min → `failed` | ❌ | Should have before real calls. |
| 4.7 | Idempotent `escalate` | 🟡 | Soft block. |
| 4.8 | SOS limited to open journeys | 🟡 | Safety risk once escalation is real. |
| 4.9 | Lease claim and expiry for `claimed` | ✅ | |
| 4.10 | `call-context` with version, consent, retry policy | ✅ | |
| 4.11 | Internal changes and proposal apply with `source=voice_call` | ✅ | |
| 4.12 | Migrations owned by the web app | ⚪ none exist | Risk: every item above that changes an existing table needs a manual `ALTER`. |
| 4.13 | `/internal/v1` reachable only from the voice service (Render private network) | ❌ deploy config | Before production. |

## 5. Prioritised list of what's left

**P0: blocks the voice service**

1. **Agree the stream event schema** (split §6.1) and put it in `INTERNAL_API.md`. Make every outbox payload carry `type`, `journey_id`, `check_in_id`, `version`, `occurred_at` and, for `checkin.due`, `attempt`. Bump `version` on SOS or carry the current one.
2. **`checkin.due` in the ticker** (`worker.py` + `domain/checkins.py`): due `pending` rows on active journeys, one outbox row per `(check_in_id, attempt)`. This needs `check_in_id`/`attempt` columns (or a dedupe key) on `outbox_events` with a unique index.
3. **Outbox relay to Redis Streams**: add `redis` and a `REDIS_URL` setting, a relay loop in the worker under the advisory lock, `voice:sos` for `sos.requested` and `voice:checkins` for the rest, `delivered_at` on success, rows left alone if Redis is down.
4. **Retry path** (Q5): let `/checkins/due` return retry-eligible rows, allow claim and `started` for attempt N+1, and document it. Without this, retries aren't crash-safe and can't record their call start.
5. **Add migrations** (Alembic or numbered SQL) before items 2 to 4 alter existing tables on Neon.

**P1: needed before real calls**

6. `Idempotency-Key` middleware for `/internal/v1` writes, with an `idempotency_keys` table (24 h retention).
7. Make `escalate` idempotent for a repeat with the same reason.
8. Restrict SOS (web, voice and internal) to open journeys, or record the decision.
9. Stuck `in_progress` timeout in the worker (Q6).
10. Outcome on a journey finished while `claimed`: store it as spec §7 says instead of 409, or update the spec.
11. `call-context` on a draft or a journey with no contact: return 409, not a 500 from an `assert`.

**P2: hardening and spec polish**

12. Tests for the SSE stream, outbox payloads per topic, retries, SOS on finished journeys and the confirm race.
13. `If-Match` on cancel, complete, revert and proposal apply.
14. Refresh-token reuse detection.
15. Move the auth rate limit to Postgres or Redis before running more than one instance.
16. Switch the SSE poll to `LISTEN/NOTIFY` (and include check-in changes in the signal) as dashboards grow.
17. Render private network for `/internal/v1`; consider Pipecat smart turn detection.

## 6. Intentional differences already recorded in `DECISIONS.md`

No Alembic (owner's instruction), no `AuthProvider` interface, no `citext`, uuid4 ids, no CORS (Next rewrite), per-user SSE stream, in-memory rate limit, profile-language replies, cadence restarts from "now" on changes, no `share_location` change type, Langfuse SDK instead of a hand-built OTLP exporter, Pipecat 1.18 `PipelineWorker`/`WorkerRunner` instead of `PipelineTask`.
