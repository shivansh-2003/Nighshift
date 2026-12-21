# NightShift web app backend: progress review

**Date:** 20 Dec 2026
**Compared against:** `docs/NightShift-WebApp-Responsibilities.md` (v1, 20 Dec 2026), areas §2 to §16 and the §17 backlog.
**Baseline:** `docs/Backend-Status-Audit.md` (commit `2026f5f`, 77 tests).
**Code reviewed:** commit `7ae3feb` ("Restructure web-service and add voice-service plumbing") **plus the uncommitted working tree** (25 modified files, 10 untracked files including `render.yaml`, migrations `0003` and `0004`, `app/api/idempotency.py`, `app/domain/idempotency.py`, `ops.py`, `retention.py`, `app/core/logs.py`, `metrics.py`, `app/models/idempotency.py`).
**Scope:** read-only. No code was changed.

**Legend:** ✅ done · 🟡 partial · ❌ missing · ⚪ intentionally different (in `DECISIONS.md`) · 🔮 later iteration by design

## 1. Headline

Almost the whole §17 backlog from the responsibilities doc is now built. All five P0 items are in commit `7ae3feb`, and P1 items 6 to 12 plus P2 items 13 to 17 are written but **not committed yet**. **98 tests pass** (up from 77), `ruff check`, `ruff format --check`, the CI `mypy` set and `alembic upgrade head && alembic check` are all clean.

Nothing on the web app side blocks the voice service from starting work now: the stream event schema, `checkin.due`, the Redis relay, crash-safe retries, `Idempotency-Key`, idempotent escalate, SOS rules, the stuck-call timeout and the private internal deployment all exist and are tested.

What's left is small, with one real safety gap: **if the voice service crashes after the last retry of a check-in (or the scheduler marks the last attempt as a stuck call), nothing ever tells anyone to escalate.** Neither the stream nor `/checkins/due` surfaces "retries used up, not escalated". That should be closed before real calls (see §4, item 1).

The other big risk is operational: about half of this work exists only in the working tree on one laptop.

## 2. Test run

Run on a copy of `web-service/` in a cloud sandbox with Postgres 16 (CI uses 17):

```
uv sync --locked
TEST_DATABASE_URL=postgresql://nightshift:nightshift@localhost:5432/nightshift_test uv run pytest -q
98 passed in 9.76s
uv run ruff check .                 All checks passed!
uv run ruff format --check .        63 files already formatted
uv run mypy app/domain app/core/observability.py app/relay.py app/api/idempotency.py
                                    Success: no issues found in 15 source files
uv run alembic upgrade head && uv run alembic check
                                    No new upgrade operations detected.
```

The Playwright suite in `web/` and the LLM eval (`evals/journey_nlu.py`, needs an OpenAI key) were not run. `render.yaml` was read but not deployed.

## 3. Area by area

| § | Area | Audit status | Now | What changed since the audit |
|---|---|---|---|---|
| 2 | Auth and users | ✅ | ✅ | Refresh-token reuse detection and a Postgres-backed rate limiter (uncommitted) |
| 3 | Profile, defaults, contacts | ✅ | ✅ | No change |
| 4 | Consent lifecycle | 🔮 | 🔮 | No change (hook only, by design) |
| 5 | Journey domain and state machine | ✅ | ✅ | Idempotent escalate, SOS limited to open journeys, `assert` narrowing removed |
| 6 | Change proposals and versioning | ✅ | ✅ | `If-Match` on cancel, complete, revert, proposal apply |
| 7 | Check-in schedule | ✅ | ✅ | No behavioural change |
| 8 | Scheduler and outbox | 🟡 | ✅ | Event schema, `checkin.due`, Redis relay, stuck-call timeout, retention, SOS lag alert |
| 9 | Internal API | 🟡 | ✅ (one gap) | Crash-safe retries, `Idempotency-Key`, outcome guards, claim timing, call-context 409 |
| 10 | Web voice agent | ✅ | ✅ | Hindi/Hinglish eval run (7/7, per plan); smart turn left out by decision |
| 11 | Dashboard REST and SSE | ✅ ⚪ | ✅ ⚪ | Signal now includes check-in changes; stream test added |
| 12 | SOS handling | 🟡 | ✅ | Status check, version on the event, 60 s fold |
| 13 | Data model | 🟡 | ✅ | `idempotency_keys`, outbox `check_in_id`/`attempt` + unique index, `rate_limit_hits`, `previous_refresh_hash` |
| 14 | Security | 🟡 | 🟡 | Internal routes split into a private service; not deployed yet |
| 15 | Observability | ✅ | ✅ | `/readyz` lag, `/metrics`, JSON logs with phone masking, request id |
| 16 | Migrations and deployment | ❌ ⚪ | 🟡 | Alembic `0001`–`0004`, CI `alembic check`, `render.yaml`; not deployed, partly uncommitted |

### §2 Auth and users ✅

- Refresh-token reuse: rotation stores the old hash in `auth_sessions.previous_refresh_hash`; replaying it more than 10 s after rotation revokes the session (`app/core/auth.py:87-100`, `rotate_session` at :102). Test `test_reusing_a_rotated_refresh_token_ends_the_session`.
- Rate limit moved from memory to Postgres (`RateLimit` at `app/core/auth.py:175`, table `rate_limit_hits` in migration `0004`, purged hourly by the worker). Test `test_rate_limit_is_shared_between_instances`.
- Still ⚪ by decision: no `AuthProvider` interface, no `citext`.

### §3 Profile, defaults and trusted contacts ✅

Unchanged. `priority` exists on `emergency_contacts` (`app/models/contacts.py:38`) but nothing uses it yet; fallback by priority is iteration 4.

### §4 Consent lifecycle 🔮

Unchanged and correct for this iteration: `consent_status` and `consent_updated_at` columns exist, `is_escalation_eligible` (`app/domain/contacts.py:21`) accepts `NULL` or `accepted`, and `call-context` returns `consent_status`. No invitation, accept, decline or revoke flow.

### §5 Journey domain layer and state machine ✅

- `escalate` (`app/domain/journeys.py:336`): a repeat with the same reason returns the journey and writes nothing; a different reason on an escalated journey is 409. Test `test_escalate_is_idempotent_for_the_same_reason`.
- `request_sos` (`app/domain/journeys.py:368`): see §12.
- `assert` narrowing replaced with `NotFound`/`Conflict`/`Invalid` (DECISIONS, "Before real calls").
- Concurrent confirm race now tested (`test_two_confirms_racing_start_only_one_journey`).

### §6 Change proposals and versioning ✅

`If-Match` / `base_version` now on cancel, complete, revert and proposal apply (`app/api/journeys.py`). Test `test_if_match_guards_every_mutating_journey_endpoint`. Without the header, behaviour is unchanged.

### §7 Check-in schedule ✅

Pure functions unchanged in behaviour (`app/domain/schedule.py`, small edits only). ⚪ cadence still restarts from "now" after a change. The open question in `docs/web_service_plan.md` about a per-attempt `check_in_attempts` table is still undecided; today a retry overwrites the row and earlier attempts live only in events.

### §8 Scheduler and outbox ✅

- **Event schema:** every outbox row carries `type, journey_id, check_in_id, version, occurred_at, attempt`; `event_id` is the row id, added by the relay (`app/domain/events.py:165`). Documented in `docs/INTERNAL_API.md` "Stream events". Test `test_every_topic_carries_the_stream_schema`.
- **`checkin.due`:** `checkins.emit_due` (`app/domain/checkins.py:67`) runs every tick and inserts one row per `(check_in_id, attempt)` with `ON CONFLICT DO NOTHING`, guarded by the partial unique index `uq_outbox_checkin_due` (migration `0002`). Retries are announced with `attempt + 1`. Tests `test_checkin_due_is_announced_once_per_attempt`, `test_retry_is_found_claimed_and_announced_after_the_gap`.
- **Relay:** `app/relay.py`, once a second under its own advisory lock, `FOR UPDATE SKIP LOCKED`, `XADD` to `voice:sos` or `voice:checkins`, `delivered_at` set only after success, stops at the first Redis error to keep order. Test `test_relay_routes_topics_and_survives_redis_outage`.
- **Stuck calls:** `checkins.fail_stuck` (`app/domain/checkins.py:266`) marks `in_progress` rows older than `CHECKIN_STUCK_MIN` (15) as `failed`, which makes them retryable. Test `test_stuck_calls_fail_and_become_retryable`.
- **Retention and housekeeping:** idempotency keys purged every tick, retention and rate-limit rows hourly (`app/worker.py:38-42`, `app/domain/retention.py`).
- 🟡 **Gap: no event when retries run out.** See §4 item 1.
- Note: a lease that expires puts the check-in back to `pending` without a new `checkin.due` (DECISIONS). The voice service must therefore keep polling `/checkins/due`; Redis alone is not enough. `INTERNAL_API.md` says so.

### §9 Internal API ✅ (one gap)

- **Retry path:** `list_due` and `claim` (`app/domain/checkins.py:36-147`) handle missed rows with retries left and the gap passed; a retry claim sets `attempt + 1` and clears `outcome_at`; `started` and `outcome` work for retries.
- **`Idempotency-Key`:** a route class on the whole internal router (`app/api/idempotency.py`), key claimed before the handler runs, only 2xx stored, 422 on a different body, 409 while running, 24 h retention (`app/domain/idempotency.py`, migration `0003`). Test `test_idempotency_key_replays_and_rejects_a_different_body`.
- **Outcome guards:** outcome on a never-claimed `pending` row is 409; outcome on a journey that ended while claimed is stored (`record_outcome`, `app/domain/checkins.py:159`). Test `test_outcome_after_the_journey_ended_is_stored`.
- **Claim timing:** a pending check-in can't be claimed before `due_at` (`checkins.py:131`).
- **`call-context`** on a draft or a journey with no contact is 409 (`checkins.py:229`). Test `test_call_context_on_a_draft_is_409_not_500`.
- Small issues found while reading (none blocking):
  - A crash between the handler's commit and `idempotency.finish` leaves the key "running" until the 24 h purge, so a retry with the same key gets 409 for a day. Give running keys a timeout (for example 60 s) and treat older ones as free.
  - If a claim lease expires after the call was dialled but before `started` is posted, the row goes back to `pending` and the later outcome is refused with 409 ("Claim first"). The voice service should post `started` as soon as Twilio returns a call SID, and should use a lease comfortably longer than dial time.
  - `mark_started` doesn't check `claimed_by` or that the lease is still live.
  - A higher-attempt outcome can be posted on a row that already has an outcome without claiming that attempt first (`checkins.py:183`). Harmless today, but it bypasses the lease.

### §10 Web voice agent and tools ✅

Only small edits (`app/voice/tools.py`, SOS now raises the 409 copy on a finished journey). The plan records the Hindi/Hinglish eval as run (7/7); I didn't re-run it. Smart turn detection stays unwired by decision (DECISIONS, "Hardening").

### §11 Dashboard REST and SSE ✅ ⚪

The SSE signal now includes `check_ins.updated_at`, so claim and `started` reach the dashboard in about a second. Test `test_stream_needs_sign_in_and_signal_sees_check_in_changes`. Still polling once a second per open dashboard; `LISTEN/NOTIFY` deferred until load needs it. `web/lib/api-types.ts` was regenerated; I didn't run the web e2e suite.

### §12 SOS handling ✅

`request_sos` (`app/domain/journeys.py:368`) accepts only `scheduled`, `active` and `escalated` journeys (409 with "call 112" copy otherwise), on all three paths (web, browser voice, internal). The outbox payload carries the current version. A repeat within 60 s is logged with `folded: true` and emits no second `sos.requested`. Test `test_sos_only_on_open_journeys_and_repeats_fold`. Minor: the internal `/sos` route loads the journey without a row lock, so two simultaneous SOS requests could both emit; the voice service dedupes on `event_id` anyway, so this is cosmetic.

### §13 Data model ✅

New since the audit: `idempotency_keys` (`app/models/idempotency.py`), `outbox_events.check_in_id` and `attempt` with FK, unique partial index and an undelivered index (migration `0002`), `rate_limit_hits` and `auth_sessions.previous_refresh_hash` (migration `0004`). `alembic check` confirms the migrations match the models. Still open: per-attempt history table (undecided), location capture (iteration 4).

### §14 Security 🟡

`build(servePublic, serveInternal)` (`app/main.py:226`) means the public API simply has no `/internal` routes, and `render.yaml` runs `/internal/v1` as a Render private service (`pserv`), with Redis on the private network only. Test `test_each_deployment_serves_only_its_own_routes`. It stays 🟡 only because none of this is deployed or committed. Minor: `/readyz` on the public API is unauthenticated and reports outbox counts and ages; harmless, but you could trim it to `ok` and keep the detail on `/metrics`.

### §15 Observability ✅

`/readyz` reports the last tick and outbox lag and returns 503 only if the scheduler stalls; `/metrics` (service token) gives Prometheus text; the worker logs an error every tick while an SOS is undelivered for more than 30 s; JSON logs with request id and phone masking (`app/core/logs.py`, `app/core/metrics.py`, `app/domain/ops.py`). Counters are per process, which is fine with one instance. Nothing scrapes `/metrics` or alerts on the SOS log line yet; that's a Render or log-drain setting.

### §16 Migrations and deployment 🟡

Alembic is in (`web-service/migrations/`, `0001_baseline` to `0004`), the app uses `alembic upgrade head` (Render `preDeployCommand`), tests still use `create_all`, and CI runs `alembic upgrade head && alembic check`. `render.yaml` defines `nightshift-api` (public, worker and relay), `nightshift-internal` (private) and `nightshift-redis` (`noeviction`). Open points: `0003`, `0004` and `render.yaml` are untracked; nothing has been deployed; the private service has no `preDeployCommand`, so deploy the API (which migrates) first when a release changes the schema.

## 4. What's still left, in priority order

**P0: do now**

1. **Commit the working tree.** P1 and P2 work, migrations `0003`/`0004` and `render.yaml` exist only on this machine. Suggested split: one commit for "before real calls" (idempotency, SOS, escalate, guards, stuck calls, private service) and one for "hardening" (auth, SSE, observability, retention).

**P1: before real calls**

2. **Escalation backstop when retries run out.** The voice service decides to escalate after the last missed attempt, in memory. If it crashes after posting that outcome, or the scheduler marks the last attempt `failed` via `fail_stuck`, no stream event fires and `/checkins/due` no longer lists the row, so nobody escalates. Suggested fix on the web side: when a missed outcome (or `fail_stuck`) leaves `attempt >= retry_attempts` on an active journey, write a deduped outbox event such as `checkin.exhausted` (unique on `check_in_id`) and have the voice service escalate on it; or add a `/checkins/exhausted` sweep. Needs a quick agreement with the voice-service design (split §5.3).
3. **Stale idempotency keys.** Treat a "running" key older than about a minute as free, so a crash mid-request doesn't block the caller's retry for 24 h.
4. **Deploy `render.yaml`** and confirm the public hostname returns 404 for `/internal/v1`, then point a log alert at the "sos.requested undelivered" line.

**P2: cleanup and decisions**

5. Decide the per-attempt history question (`check_in_attempts` table or events only) before the voice service starts writing real attempts.
6. Decide split Q8 (does an app SOS call the traveller first or go straight to the contact). It's a voice-service behaviour, but the web copy depends on it.
7. Update the status tables in `NightShift-WebApp-Responsibilities.md` (§1.2 and each area) and close out `docs/web_service_plan.md`, as its own "Done when" list asks.
8. Small guards: `mark_started` checks `claimed_by`; a higher-attempt outcome requires that attempt to be claimed; lock the journey row in the internal `/sos` route.
9. Run the web Playwright suite against the new API types.
10. The "code quality" track in the plan: the codebase now mixes `camelCase` (`retryReady`, `dueOrRetry`, `streamFor`, `tickDone`) with `snake_case`; settle the naming rule before the rename.

**Iteration 4 (unchanged):** consent invitations and lifecycle, fallback by contact `priority`, location capture.

## 5. Does anything still block the voice service?

No hard blocker. Everything the split doc asked of the web app (§4.1 to §4.13 in the audit) is built and tested: event schema, `checkin.due`, Redis relay, retries that survive a crash, idempotency keys, idempotent escalate, SOS limits, stuck-call timeout, call-context, private internal API. The voice service can start against `docs/INTERNAL_API.md` today, with three things to agree first:

- the escalation backstop when retries run out (item 2 above);
- that the voice service **must** keep polling `/checkins/due` as well as reading Redis, because an expired lease emits no new event;
- that it posts `started` as soon as a call SID exists, and uses `Idempotency-Key: <call_sid>:<action>` on every write.
