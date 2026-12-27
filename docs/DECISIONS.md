# Decisions

Choices made while building, each with a one-line reason. Newest sections at the bottom of each list.

## Safety calls to review

Spec §0.6 says not to invent safety behaviour. These are the places where the spec left a gap and I picked the most conservative reading; each needs a yes from the product owner.

- **SOS texts the contact from this service.** Web and voice SOS write an event, an `sos.requested` outbox item and a queued text, so an alert needs neither Redis nor the voice service. The traveller is told who is being alerted, or that nobody can be, and always to call 112; never that someone was reached.
- **`help_requested` outcomes don't escalate by themselves.** The calling service decides and calls `/escalate`, keeping one place that triggers escalation.
- **An escalated journey can still be completed or cancelled** by the traveller ("I'm home" after a missed call is the common case).
- **`consent_status` `NULL` counts as eligible only while `CONSENT_REQUIRED` is off**; any other value except `accepted` blocks a contact from being chosen, restored by undo, or used.
- **An alert says only what both sides agreed to.** Journey details and location need the traveller's and the contact's permission, and location is off until the traveller turns it on. Only the newest position is kept, and it is deleted 24 hours after the journey ends (48 hours old at most).
- **Pauses end at most 60 min after the expected arrival**, and check-ins inside the window collapse into one at its end, so a pause can't silently switch monitoring off.
- **A scheduled journey that comes due while another is active stays scheduled** rather than starting a second active journey (only one may be active).

## Domain

- Journey changes live in `app/domain/changes.py`, next to `journeys.py`. It is still one domain layer, just split so neither file gets unwieldy.
- When the ETA or the interval changes, the cadence restarts from now: the next check-in is one interval after the change, not on the old grid. Resolved, in-flight and overdue check-ins are kept.
- A journey confirmed late, or started late by the worker, restarts its cadence from the actual start.
- Draft edits don't write journey events; only creation, confirmation and later changes do. Otherwise the log fills with per-field noise from voice.
- Event kinds were added for changes the spec lists but doesn't name: `eta_changed` (set_arrival), `travel_mode_reported`, `checkin_interval_changed`.
- No `share_location` change type, because it isn't in the spec's change enum. It's set in the draft or the defaults.
- Changes made through the internal API are logged with `actor=traveller_voice_call`: the traveller said them on the call. The calling service's own writes use `calling_service`.
- Draft responses include `checkin_preview`, the times calls would happen if the traveller started now. The review screen and the voice agent both read it, so neither computes times.
- Texts go to Twilio's Messages API with `httpx`, not Twilio's library: it is one request, and the library blocks the event loop. An API key sends; the auth token only checks delivery results.
- Problem-details extras can't override `type`, `title`, `status` or `detail`. A check-in `409` once returned `"status": "claimed"`.

## API and auth

- First-party auth only, with no `AuthProvider` interface yet. `app/core/auth.py` (`current_user`, `start_session`) and `api/account.py` are the swap point; an interface with one implementation is premature. `AUTH_PROVIDER`, `SUPABASE_JWKS_URL` and `CLERK_JWKS_URL` were left out of `.env.example` for the same reason.
- Emails are lowercased on the way in instead of using `citext`, which saves a Postgres extension.
- IDs are `uuid4`, because Postgres 17 has no built-in uuid7 and order comes from timestamps anyway.
- The auth rate limit is in memory (`AUTH_RATE_LIMIT_PER_MIN`, default 10). That's fine for one instance; move it to Postgres or Redis when running several.
- The DB session is a FastAPI dependency with `scope="function"`, so the transaction commits before the response goes out. With the default scope, a client could read its own write before it was committed.
- **Live updates use one SSE stream per user** (`/journeys/stream`), not one per journey. The dashboard and the detail page both just re-fetch on `{"changed": true}`.
- SSE is a plain `StreamingResponse` with `Cache-Control: no-cache, no-transform`. FastAPI's `EventSourceResponse` sent only `no-cache`, and Next's rewrite proxy then gzipped and buffered the stream, so events never arrived through the web app. Clients also re-fetch when the stream (re)opens, to cover changes made while it was connecting.
- The stream polls the DB every second for each open connection. Switch to `LISTEN/NOTIFY` when many dashboards are open at once.
- **No CORS.** Next rewrites `/api/*` to the API, so cookies are first-party and `SameSite=Lax` works without a shared parent domain. `WEB_ORIGIN` isn't needed. The voice websocket goes to the API directly with a single-use, 60-second token in the query string, because cookies aren't reliable on cross-origin websockets.
- The voice websocket accepts the connection before closing with `4401` (bad token) or `1013` (draining). Starlette turns a close before `accept()` into a bare HTTP 403, and the client never sees the reason.
- Retries are the calling service's job: it reads `retry_policy` and posts later attempts on the same check-in. A check-in therefore has one row with an `attempt` counter, not a row per call.
- The outbox cursor is a bigserial id. A late-committing transaction can land behind a cursor that has already moved past it, so the calling service must re-read `call-context` before each call (documented in `INTERNAL_API.md`).

## Database and configuration

- **Neon is the cloud Postgres.** `DATABASE_URL` takes Neon's connection string exactly as printed. `app.config.asyncpg_url` sets the asyncpg driver, turns `sslmode` into asyncpg's `ssl` argument and drops `channel_binding`, which asyncpg doesn't support (TLS and SCRAM still apply). It's the same code path for local Postgres, so there's nothing Neon-specific to switch.
- **Use Neon's direct host, not `-pooler`.** One backend instance holds a small pool, well under Neon's direct-connection limit. Asyncpg's named prepared statements need extra care behind PgBouncer's transaction pooling. Switch to the pooler when running many instances.
- `pool_pre_ping` stays on, because Neon drops connections when an idle compute suspends. In practice the 30 s worker keeps the compute awake, so it bills as always-on.
- One `.env` at the repo root, found by absolute path, so `pytest`, scripts and the server read the same file from any directory. Real environment variables win. The web app's single setting (`API_ORIGIN`) stays in Next's own env files, since Next only reads its own directory.
- Tests use `TEST_DATABASE_URL` only (environment variable, then `.env`) and never `DATABASE_URL`, because they truncate every table.
- `web-service/requirements.txt` lists direct runtime dependencies for pip-based installs. `pyproject.toml` and `uv.lock` remain the source of truth for the locked environment.

## Language

- **The agent replies in the profile's `preferred_language`, not in whatever the traveller speaks.** This departs from spec §8.4 and was chosen by the product owner: the TTS voice is set to the profile language (§8), so replying in another language risks garbled speech. The agent still understands English, Hindi and Hinglish. Hindi replies are in Devanagari, with everyday English words allowed.
- `preferred_language` (traveller and contact) accepts only `en` and `hi`, the languages the voice stack speaks. Before, any code was accepted and quietly got an English voice. Adding one means extending `Lang` in `schemas.py` and the two maps in `voice/services.py`; an import-time assert keeps them in step.
- Tool arguments are English even when the conversation isn't: time phrases for `resolve_time` and relationship words in `contact_ref`. The parsers are deterministic: "20 minute mein" or "साढ़े दस बजे" didn't parse, and "behen" or "mummy" didn't match a saved sister or mother. Saved names and aliases (such as "didi") pass through unchanged.
- AssemblyAI STT is told to expect English and Hindi (profile language first) so it keeps code-switching. Without that it doesn't steer toward Hindi. Sarvam is in `codemix` mode with auto-detect, and ElevenLabs auto-detects.
- Known gap: AssemblyAI TTS has no Hindi voice. With `TTS_PROVIDER=assemblyai`, Hindi-profile travellers would hear Hindi text in an English voice. Use Sarvam, ElevenLabs or Smallest for them.
- Error messages, event summaries and the SOS text are English. The web app is English-only, and on a call the agent rephrases tool errors in the reply language.

## Schema

- **Alembic owns the schema** (`web-service/migrations`, `alembic upgrade head`; Render runs it before each deploy). This reverses the earlier "no migration tool" decision, because the voice service needs new columns on tables that already hold data. `0001` is the baseline of the old `create_all` schema: on a database that already has the tables, run `alembic stamp 0001` once. `create_tables()` remains for tests only (the fixture drops and recreates, since `create_all` never alters a table). CI runs `alembic upgrade head && alembic check` on an empty database, so a model change without a migration fails.

## Observability

- **The Langfuse SDK, not a hand-built OTLP exporter.** `app/core/observability.py` creates one `Langfuse` client, which registers the OpenTelemetry tracer provider that Pipecat's tracing already writes to. Spans export through Langfuse's own exporter, and the SDK supplies trace attributes, masking, flushing and experiments. Langfuse's docs recommend the SDK over raw OTel for Python.
- **Pipecat spans are allowed through explicitly.** Langfuse 5 exports only its own spans, spans with `gen_ai.*` attributes and known LLM instrumentations by default. Pipecat isn't on that list, so its conversation and turn spans (the trace's skeleton) were dropped. `should_export_span` adds the `pipecat` scopes, and a test fails without it.
- **Trace attributes come from `propagate_attributes`, not Pipecat's `additional_span_attributes`.** It wraps the pipeline run, so every span in the session gets the user id, session id, trace name, tags and metadata. With Pipecat's option, only the conversation span would have them.
- **Phone numbers are masked at export** (`mask_otel_spans`) across every attribute of every span, using libphonenumber's matcher. Region `IN` is assumed for numbers without a country code. This catches numbers a traveller says, which STT puts in transcripts. If masking fails, Langfuse drops the batch, so it fails closed. Numbers spoken as words aren't caught.
- The trace's `journey_id` is empty for create sessions, because the draft is created mid-session.
- `LANGFUSE_HOST` is now `LANGFUSE_BASE_URL`, the SDK's current name (`HOST` is deprecated). Keys are passed from settings because the SDK reads only the process environment, not `.env`.
- The eval uses `Langfuse.run_experiment` and `langfuse.openai`. Runs are comparable in Langfuse, with a boolean score per utterance and token usage per call. Without keys the same code runs locally.

## Library differences from the spec

- **Pipecat 1.18:** `PipelineTask` is replaced by `PipelineWorker` run by `WorkerRunner`. `idle_timeout_secs` lives on the worker.
- **Pipecat 1.18:** `reasoning_effort` goes through `OpenAILLMService.Settings(extra=…)`, which is merged into every request. There's a test for this.
- **Pipecat 1.18:** Sarvam TTS defaults to `bulbul:v3`, so `bulbul:v4-flash` is set explicitly.
- **Next.js 16:** middleware is `proxy.ts`. The `typecheck` script runs `next typegen` first, because route types such as `LayoutProps` are generated and a fresh checkout fails without them.
- **FastAPI CLI:** with no `app/__init__.py`, `fastapi dev` can't discover the app, so `[tool.fastapi] entrypoint` in `pyproject.toml` tells it.
- The app's own `types.py` shadowed the stdlib `types` module, so it's named `nlu_types.py`.

## Frontend

- Plain Tailwind components in `components/ui.tsx` instead of shadcn/ui. A dozen small components don't justify a generator and Radix.
- The browser uses `@pipecat-ai/client-js` directly; `client-react` was skipped. One component (`VoicePanel`) owns the client, so React bindings would add a dependency for no gain.
- API types are generated from FastAPI's OpenAPI (`pnpm gen:api`) into `lib/api-types.ts`, so the client can't drift from the server.

## Infra and tests

- Local development used Homebrew Postgres 17. `docker-compose.yml` is still provided, and CI uses a Postgres service container.
- The LLM eval uses canned tool replies (no DB): it checks what the model asks for, given the real prompt, session facts and tool schemas. Domain effects are covered by the voice tool tests.
- Playwright starts the web app itself and expects the API to be running. CI starts it with a high auth rate limit because every test signs up a new user.

## Frontend redesign (docs/design.md), 16 Dec 2026

- Sheets and dialogs use the native `<dialog>`; `vaul` and Radix/shadcn were not added.
- English only: the Hindi language option and the landing "Voices and languages" section are left out.
- Landing copy says calls and contact alerts aren't live yet, because the calling service isn't built.
- "Hear a check-in" uses the browser's speech synthesis; there is no recorded audio sample.
- The sticky scroll scene is a simple three-card reveal.
- `web` sends a fresh position every 30 seconds while the journey page is open, not `watchPosition`, which stays silent while someone stands still and would make a right position look old.
- Not built: `/how-it-works`, Privacy and Terms pages.
- To test without touching real data: run a second API and web build, then `WEB_URL=… API_ORIGIN=… pnpm e2e`.

## Voice-service plumbing, 20 Dec 2026

- **Outbox rows are the stream events.** `events.outbox` writes `{type, journey_id, check_in_id, version, occurred_at, attempt}`; `event_id` is the row id. The old `status` and SOS `note` were dropped from payloads: events carry ids, and the consumer re-reads `call-context`.
- **`checkin.due` comes from the 30 s tick**, one row per `(check_in_id, attempt)` by a partial unique index, inserted with `ON CONFLICT DO NOTHING`. A claim lease that expires puts the check-in back to `pending` without a new event, so the poll on `/checkins/due` stays the safety net.
- **A retry is a claim on the same check-in.** Claiming a missed check-in (retries left, gap passed) sets `attempt + 1` and clears `outcome_at`, so the new attempt can post its own outcome. Earlier attempts live only in the journey's events.
- **The relay runs in the API process**, once a second under its own advisory lock, only when `REDIS_URL` is set. It is separate from the 30 s tick so an SOS isn't delayed by up to 30 s. At-least-once; consumers dedupe on `event_id`.

## Before real calls, 20 Dec 2026

- **Outcome on a journey that ended while claimed is stored** (spec §7), not refused. The call happened; the log should say so. It never changes the journey status. An outcome on a never-claimed `pending` row is refused.
- **SOS is accepted only on `scheduled`, `active` and `escalated` journeys.** A finished or draft journey returns `409` with "call 112" copy, so it can never alert a contact. The event carries the current version rather than bumping it, so an SOS doesn't invalidate the traveller's open edits. A repeat within 60 s is logged but folded into the first.
- **Idempotency is a route class on the internal router**, claiming the key before the handler runs (so concurrent repeats can't both execute) and storing only `2xx` responses (so a failed request can be retried with the same key).
- **A claim needs `due_at <= now`.** A replayed or buggy stream message can't place a call early.
- **Stuck calls are detected by `updated_at`** (set when `started` is posted), 15 minutes by default.
- **One codebase, two deployments** (`render.yaml`): the public API serves no `/internal` routes and the private service serves no `/api` routes, controlled by `SERVE_PUBLIC` and `SERVE_INTERNAL`. The scheduler and relay run on the public service.
- `assert` is no longer used to narrow types in the app; missing data raises a `NotFound`, `Conflict` or `Invalid` (a 4xx, not a 500). Import-time invariants at module level remain.

## Hardening, 20 Dec 2026

- **Refresh-token reuse:** rotation keeps the session row and stores the previous token's hash. Presenting that old hash more than 10 s after the rotation revokes the whole session, so neither a thief's newer token nor the owner's works until they sign in again. Within 10 s it is treated as two tabs refreshing at once and just fails.
- **The auth rate limit is in Postgres** (`rate_limit_hits`, one row per attempt, sliding 60 s window), so several instances share it. A rejected attempt still counts. Rows older than an hour are purged.
- **`If-Match` / `base_version`** now works on cancel, complete, revert and proposal apply, as on confirm, draft patch and changes. Without it nothing changes.
- **The SSE signal** includes `check_ins.updated_at`, so a claim or `started` reaches the dashboard in about a second. Still polling; switch to `LISTEN/NOTIFY` when many dashboards are open at once.
- **Observability:** `/readyz` reports the last scheduler tick and outbox lag, and returns 503 only if the scheduler is enabled but has stopped (no calls would be announced). It does not fail on a Redis outage, which would take the API out of rotation for nothing. `/metrics` (service token) has Prometheus text: outbox gauges, and per-process counters for expired leases, stuck calls and claim conflicts. The scheduler logs an error every tick while an `sos.requested` row has been undelivered for more than 30 s; point the log alert there. Logs are one JSON object per line with a request id (`X-Request-ID` echoed) and phone numbers masked.
- **Retention (proposed policy, change the settings if you disagree):** delivered outbox rows 7 days (`OUTBOX_RETENTION_DAYS`); call detail on check-ins 90 days (`OUTCOME_DETAIL_DAYS`); finished journeys and their event logs are kept forever by default (`JOURNEY_RETENTION_DAYS=0`), because deleting a traveller's history is a product decision. The worker runs the cleanup hourly. Langfuse trace retention is a project setting in Langfuse, not something this service controls: set it there.
- **Smart turn detection is not wired.** Whether it helps latency needs measuring on real calls, and there is nothing to measure against yet. Add it when the voice latency numbers say turn-ending is the slow part.

## Voice campaigns without the web app, 27 Dec 2026

- **The traveller's call uses no model.** Words decide, by allowlist: one unknown word means "ask again". A list of doubtful words was not enough: "Yes, my driver is acting weird" counted as safe.
- **Only the last question heard can be answered.** Before, "Yes" to "Are you there?" counted as "I'm okay".
- **A plain cry for help ("help me", "call the police") alerts at once.** Other danger words ask "Do you need help?" first, and anything but a clear no alerts.
- **`campaign.py` never reads `REDIS_URL`.** That is the web app's Redis, and the campaign would take its check-in events. It uses memory, or `--redis`, and refuses a Redis that holds the web app's events.
- **`campaign.py` always obeys `DIAL_ALLOWLIST`,** even with `APP_ENV=production`.
- **The time limit counts from when the check-in was due** and is optional (`retry_policy.time_limit_min`), so the web app needs no change until it wants one.
- **The bot no longer says it will try another contact,** because there is only one. If the contact is never reached in three calls, that is logged and the alert stops. Still to decide before real users.
- **Known gap:** a stranger who answers the traveller's phone and says only "yes" counts as safe. Asking "Is this Asha?" first would help, at the cost of one more question on every call.
