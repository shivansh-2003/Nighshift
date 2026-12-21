# web-service implementation plan

Temporary working file. **Delete it when every box below is ticked.**
Source: `NightShift-WebApp-Responsibilities.md` (§17 backlog), checked against the code on 20 Dec 2026.
Paths use the new layout (`app/core`, `app/models/`, `app/schemas/`). Every step must leave `pytest`, `ruff` and `mypy` green.

## Decisions needed first

- [x] **Migrations:** Alembic (chosen: Alembic), or numbered SQL files plus a `schema_migrations` table? This reverses the DECISIONS entry "no migration tool", so it needs the owner's yes. Steps 2 to 5 alter existing tables.
- [ ] **Per-attempt history:** add a `check_in_attempts` table now (retries currently overwrite the row), or keep history in events only? Decide before step 2 so the schema changes once.
- [ ] **Outcome on an ended journey:** store it on the check-in (spec §7), or keep the 409 and change the spec?
- [ ] **SOS on a finished journey:** return 409 with "call 112" copy (recommended), or record it anyway?
- [ ] **Split Q8:** does an app SOS call the traveller first, or go straight to the contact?

## P0: blocks the voice service

- [x] **1. Stream event schema.** Define `event_id, type, journey_id, check_in_id, version, occurred_at, attempt` and write it in `INTERNAL_API.md`. Make every outbox payload match (`domain/events.py` `touch` and `outbox`; `request_sos` also needs `version`). Test the payload of each topic.
- [x] **2. Migrations.** Baseline revision from the current models, then `create_tables()` only for tests. Run as the Render pre-deploy command. Files: `core/db.py`, new `migrations/`, CI.
- [x] **3. Outbox columns and `checkin.due`.** Add `check_in_id`, `attempt` and a unique `(check_in_id, attempt)` index where `topic = 'checkin.due'`, plus an index on undelivered rows (`models/journeys.py`). In `worker.py` and `domain/checkins.py`, write one `checkin.due` per due `pending` check-in on an active journey.
- [x] **4. Redis relay.** Add the `redis` dependency and settings `REDIS_URL`, `OUTBOX_RELAY_ENABLED`, `OUTBOX_RELAY_BATCH`. New relay job in the worker, under the advisory lock: `FOR UPDATE SKIP LOCKED`, `XADD` to `voice:sos` for `sos.requested` and `voice:checkins` for everything else, then set `delivered_at`. If Redis is down, leave the rows.
- [x] **5. Crash-safe retries.** `list_due` also returns missed rows (`no_answer`, `unreachable`, `failed`, `uncertain`) with `attempt < retry_attempts` and `outcome_at + retry_gap_min <= now`. `claim` accepts them and sets `attempt + 1`. `mark_started` and `record_outcome` work for retries. Update `INTERNAL_API.md`.

## P1: before real calls

- [x] **6. `Idempotency-Key`** on internal writes: `idempotency_keys` table (key, endpoint, request hash, status, response), a dependency on `/internal/v1` writes, 24 h cleanup in the worker. Same key with a different body returns 422.
- [x] **7. Idempotent `escalate`:** a repeat with the same reason returns 200 and the journey (`domain/journeys.py` `escalate`).
- [x] **8. SOS rules:** accept only `scheduled`, `active` and `escalated` journeys (web, voice and internal paths), bump or carry `version` on `sos.requested`, fold a repeat within 60 s into the first but still log it.
- [x] **9. Stuck calls:** the worker marks `in_progress` rows with no outcome after `CHECKIN_STUCK_MIN` (15) as `failed`.
- [x] **10. Outcome guards** (`domain/checkins.py` `record_outcome`): refuse an outcome on a never-claimed `pending` row; store an outcome on a journey that ended while claimed, per the decision above.
- [x] **11. `call_context`:** replace the `assert` with a 409 for a draft or a journey with no contact. Replace the other `assert` narrowing in `app/` with typed lookups that raise `NotFound` or `Conflict`.
- [x] **12. `claim` timing:** reject a claim whose `due_at` is still in the future.
- [x] **13. Private network:** `render.yaml` with the web service, optional worker, Redis and a private route for `/internal/v1`. Also refuse internal routes on the public hostname in the app.

## P2: hardening

- [x] **14. Tests** for the SSE stream, outbox payloads per topic, retry flow, SOS on finished journeys, and the concurrent-confirm race.
- [x] **15. `If-Match`** on cancel, complete, revert and proposal apply (`api/journeys.py`).
- [x] **16. Auth:** refresh-token reuse detection (revoke the whole chain), and a shared rate limiter (Postgres or Redis) before more than one instance.
- [x] **17. SSE:** include `check_ins` changes in the signal so the dashboard can show "calling you now"; later switch to `LISTEN/NOTIFY`.
- [x] **18. Observability:** `/readyz` reports last worker tick and outbox lag; metrics for undelivered rows, expired leases, stuck calls and claim 409s; alert when an `sos.requested` row is undelivered for more than 30 s; structured JSON logs with phone masking.
- [x] **19. Retention policy** for events, `outcome_detail` and Langfuse traces, with a cleanup job.
- [x] **20. Voice (half):** the Hindi/Hinglish eval ran, 7/7 passed. Smart turn detection is deliberately not wired (needs real-call latency numbers). **Voice:** wire Pipecat smart turn detection if it helps latency; run the eval on Hindi and Hinglish utterances.

## Iteration 4 (not in this plan's scope)

Consent invitations and the lifecycle, escalation fallback by `priority`, location capture. Tracked in `NightShift-WebApp-Responsibilities.md` §4.

## Code quality (separate track)

Class-based services and the no-underscore rename are waiting on your answers about wire and DB names, constants, and phasing. Do them in their own commits, after step 5, so schema work doesn't collide with mass renames.

## Done when

- [ ] All boxes above ticked.
- [ ] `INTERNAL_API.md`, `DECISIONS.md` and the Responsibilities doc status tables updated.
- [ ] This file deleted.
