# NightShift internal API (for the calling service)

Base URL `/internal/v1`, served only by the private service (`SERVE_INTERNAL`; see `render.yaml`) and never on the public hostname. Locally (local: `http://localhost:8000/internal/v1`). OpenAPI: `http://localhost:8000/docs`, tag **internal**.

The calling service **reads journeys and writes outcomes back**. It never edits journey fields directly: journey changes go through `/changes` (the same domain function as the web app). Every event written through this API has `actor="calling_service"`, except `/changes` and proposal apply, which record `actor="traveller_voice_call"` because the traveller said them on the call.

## Auth

```
Authorization: Bearer <token>
```

`INTERNAL_API_TOKENS` is a comma-separated list. Any listed token is accepted, so to rotate: add the new token, move the caller over, then remove the old one. A missing or wrong token gets `401`. No cookies, no CSRF, no CORS.

## Health and metrics

`GET /readyz` (no auth): database, last scheduler tick and outbox lag (`undelivered`, `oldest_sec`, `oldest_sos_sec`). `GET /metrics` (bearer token): the same lag as Prometheus text plus per-process counters (`leases_expired`, `stuck_calls_failed`, `claim_conflicts`). An `sos.requested` row undelivered for more than 30 s is logged as an error every 30 s.

## Idempotency-Key

Send `Idempotency-Key: <call_sid>:<action>` (for example `CA123:outcome:1`) on any `POST`. A repeat with the same key and body returns the stored `2xx` response with an `Idempotent-Replay: true` header and does nothing again. The same key with a different body or path is `422`; a repeat while the first request is still running is `409`. Only `2xx` responses are stored, so after any error you can retry with the same key. Keys are kept for 24 hours. The header is optional: without it, nothing is deduplicated (`outcome` and `claim` are idempotent on their own).

## Errors

Every error is RFC 9457 `application/problem+json`. `status` is always the HTTP status code; extra members add context:

```json
{ "type": "about:blank", "title": "Conflict", "status": 409, "detail": "This check-in is claimed.", "checkin_status": "claimed" }
```

| Status | Meaning |
|---|---|
| 401 | Bad service token |
| 404 | No such check-in or journey |
| 409 | Taken, not due yet, wrong state, or stale `base_version` (the body then includes the current `journey`) |
| 422 | Validation failed (`detail` explains; Pydantic errors carry `errors`) |

## The loop

1. Wake on a `checkin.due` stream event (see **Stream events**), and also poll `GET /checkins/due?before=<now>` as a safety net. It returns `pending` check-ins that are due and **retries that are due** (below), on `active` journeys only.
2. `POST /checkins/{id}/claim`. If you get `409`, another worker has it; move on.
3. Re-read `GET /journeys/{journey_id}/call-context`. **Skip the call** if `status` isn't `active` or this check-in's status in `checkins` isn't `claimed`; it may have been superseded by a reschedule.
4. `POST /checkins/{id}/started` with your call id once you dial.
5. `POST /checkins/{id}/outcome`. **Retries are claimed like first calls:** after a `no_answer`, `unreachable`, `failed` or `uncertain` outcome, the check-in comes back from `/checkins/due` (and a `checkin.due` event with `attempt` + 1 is sent) once `retry_policy.retry_gap_min` has passed, until `retry_policy.retry_attempts` retries are used. Claim it again (the server moves it to `attempt` + 1), post `started`, then post the outcome with that `attempt`. So a crash between attempts loses nothing.
6. All attempts missed, or the traveller asked for help: `POST /journeys/{id}/escalate`, then notify the contact and log what you did with `POST /journeys/{id}/events`.
7. Pull `GET /outbox?after=<last id>` to learn about reschedules, cancellations and SOS without waiting for the next poll.

A claim lease that runs out (`lease_sec`, default 60) returns the check-in to `pending` within about 30 s. `in_progress` has no lease, so always post an outcome (`failed` or `uncertain` if nothing else fits).

`scripts/fake_calling_service.py` runs this loop with random outcomes:

```
cd web-service && uv run python scripts/fake_calling_service.py --token dev-token-1
```

## Check-ins

### `GET /checkins/due?before=<ISO 8601>&limit=50`

`limit` 1–200. Ordered by `due_at`. Returns two kinds of row on `active` journeys: `pending` check-ins with `due_at <= before`, and missed check-ins (`status` `no_answer`, `unreachable`, `failed` or `uncertain`) with `attempt < retry_attempts` and `outcome_at + retry_gap_min <= before`. For the second kind, `attempt` is the attempt that **just failed**; the call you make is `attempt + 1`.

```json
[
  {
    "id": "60295266-5f8c-4ea2-88cb-7111404886c7",
    "journey_id": "bcf00a25-4f30-4b06-b1b7-0748ad412052",
    "seq": 1,
    "due_at": "2026-12-12T09:56:29Z",
    "status": "pending",
    "attempt": 0,
    "outcome_at": null,
    "claimed_by": null,
    "lease_expires_at": null,
    "call_sid": null
  }
]
```

### `POST /checkins/{id}/claim`

```json
{ "worker_id": "caller-1", "lease_sec": 60 }
```

`lease_sec` 10–900. A `pending` check-in that is due (`due_at` has passed; otherwise `409`) or a missed one whose retry is due can be claimed; a retry claim sets `attempt` to `attempt + 1` and clears `outcome_at`. The claim is atomic (`SELECT … FOR UPDATE SKIP LOCKED`): two workers racing for the same check-in get one `200` and one `409`. It returns the check-in with `status: "claimed"`, `claimed_by` and `lease_expires_at`. You also get `409` if the journey is no longer active.

### `POST /checkins/{id}/started`

```json
{ "call_sid": "CA123" }
```

→ `status: "in_progress"`, lease cleared.

### `POST /checkins/{id}/outcome`

```json
{
  "status": "confirmed_safe",
  "attempt": 0,
  "call_sid": "CA123",
  "detail": { "transcript_summary": "Traveller is fine" },
  "occurred_at": "2026-12-12T09:41:29+00:00"
}
```

| `status` | Journey log event |
|---|---|
| `confirmed_safe` | `checkin_confirmed_safe` (`user_confirmed`) |
| `help_requested` | `help_requested` (`user_reported`). This doesn't escalate by itself: call `/escalate` |
| `no_answer`, `unreachable`, `failed`, `uncertain` | `checkin_missed` (`system_generated`), with `data.status` |

`attempt` is 0 for the first call and 1, 2, … for retries. Rules:

- Idempotent on `(id, attempt, status)`: sending the same outcome again returns `200` with nothing new written.
- A higher `attempt` overwrites the earlier outcome. A different status for the same or a lower attempt gets `409`.
- An outcome on a check-in that was never claimed (still `pending`) is refused with `409`. Claim first.
- On a `superseded` check-in the outcome is refused with `409`.
- If the traveller finished the journey while you held the claim (`skipped`), the outcome is **stored** on the check-in and logged; it never changes the journey's status.
- A call with no outcome 15 minutes after `started` (`CHECKIN_STUCK_MIN`) is marked `failed` by the scheduler and retried like any missed call.
- Outcomes on a completed or cancelled journey are stored on the check-in but never change the journey's status.

## Journeys

### `GET /journeys/{id}/call-context`

`409` for a draft (no contact yet). Everything the in-call agent needs, in one read:

```json
{
  "journey_id": "bcf00a25-…",
  "version": 2,
  "status": "active",
  "traveller": { "name": "Asha", "language": "en", "timezone": "Asia/Kolkata", "phone_e164": "+919810000000" },
  "origin_label": "Office",
  "destination_label": "Home",
  "expected_arrival_at": "2026-12-12T10:41:29Z",
  "last_confirmed_checkin_at": "2026-12-12T09:41:29Z",
  "escalation_contact": {
    "id": "4262844d-…", "name": "Priya Sharma", "phone_e164": "+919876543210",
    "relationship": "sister", "consent_status": "accepted", "permissions": { "calls": true }
  },
  "escalation_preference": "sms_then_call",
  "alert": { "sms_status": "delivered", "sms_sent_at": "2026-12-12T10:20:03Z" },
  "share_location": true,
  "last_location": { "label": "MG Road", "recorded_at": "2026-12-12T10:14:00Z" },
  "retry_policy": { "retry_attempts": 2, "retry_gap_min": 3 },
  "travel_mode": null,
  "checkins": [
    { "id": "60295266-…", "seq": 1, "due_at": "2026-12-12T09:56:29Z", "status": "confirmed_safe" },
    { "id": "c5168dae-…", "seq": 2, "due_at": "2026-12-12T10:11:29Z", "status": "pending" }
  ],
  "recent_events": [
    { "occurred_at": "…", "kind": "journey_confirmed", "summary": "Journey from Office to Home confirmed, arriving by 10:41 AM.", "provenance": "user_confirmed" }
  ]
}
```

Phone numbers are here because the caller must dial them. Don't forward them to an LLM or a tracing backend.

Treat a `consent_status` of `null` or `accepted` as usable, and don't escalate to a contact whose consent is anything else. With `CONSENT_REQUIRED` on, a contact who was never invited is `not_invited` instead of `null`.

- `permissions.calls` false: this contact gets texts only. Don't call them.
- `escalation_preference` is the traveller's choice: `sms_then_call` or `sms_only` (text them, never call).
- `alert` is the text **this service** sent (or is sending) to the contact for the open alert; `null` if there is none. `sms_status` is `queued`, `sending`, `sent`, `delivered`, `failed` or `cancelled`.
- `origin_label`, `destination_label` and `expected_arrival_at` are `null`, and `recent_events` holds only requests for help, when the contact may not see the journey.
- `last_location` is only present during an open alert that shares it. `label` can be `null`. It is where the traveller **was** at `recorded_at`: always say how old it is.

### `POST /journeys/{id}/changes`

Same change set as the web app. `base_version` is optional; send it to get a `409` instead of acting on a stale read.

```json
{
  "changes": [
    { "type": "extend_eta", "params": { "minutes": 20 } },
    { "type": "set_escalation_contact", "params": { "contact_id": "97ccc2a3-…" } }
  ],
  "utterance": "Give me 20 more minutes and call my mother instead",
  "base_version": 2
}
```

Change types and their `params`:

| `type` | `params` | Applies |
|---|---|---|
| `extend_eta` | `{minutes}` | at once |
| `set_arrival` | `{arrival_at}` | at once |
| `report_route_change` | `{note}` | at once (logged as `user_reported`) |
| `report_travel_mode` | `{travel_mode, note?}` | at once (logged as `user_reported`) |
| `change_destination` | `{destination_label}` | after confirmation |
| `set_escalation_contact` | `{contact_id}` | after confirmation |
| `pause_checkins` | `{minutes}` | after confirmation |
| `set_checkin_interval` | `{minutes}` | after confirmation |
| `complete_journey`, `cancel_journey` | `{}` | after confirmation |

The response splits what was applied from what waits for a yes:

```json
{
  "applied_now": [{ "type": "extend_eta", "params": { "minutes": 20 } }],
  "proposal": {
    "id": "a80233a1-…", "status": "proposed", "source": "voice_call", "base_version": 3,
    "changes": [{ "type": "set_escalation_contact", "params": { "contact_id": "97ccc2a3-…" } }],
    "proposed_at": "…", "utterance": "Give me 20 more minutes and call my mother instead"
  },
  "journey": { "id": "bcf00a25-…", "status": "active", "version": 3, "expected_arrival_at": "2026-12-12T11:01:29Z", "…": "…" }
}
```

A new proposal replaces any earlier open one. Proposals expire after 5 minutes.

### `POST /journeys/{id}/proposals/{proposal_id}/apply`

The traveller said yes on the call. No body. Returns the journey detail (same shape as `/escalate`). `409` if the proposal expired, was already decided, or the journey changed since it was made.

### `POST /journeys/{id}/escalate`

```json
{ "reason": "missed_checkins", "detail": { "missed_checkin_ids": ["…"] } }
```

`reason` is `missed_checkins` or `sos`. A repeat with the same reason is `200` with the journey and writes nothing; a different reason on an escalated journey is `409`. This also queues the alert text to the contact, once per alert. The journey becomes `escalated` and the dashboard shows it within about a second. Returns `{journey, next_checkin_at, escalation_contact, checkins, events, proposal}`. An escalated journey can still be completed or cancelled by the traveller.

### `POST /journeys/{id}/events` → `201`

Append what you did, for the traveller's journey log:

```json
{ "kind": "contact_sms_sent", "provenance": "system_generated", "summary": "SMS sent to Priya Sharma.", "data": { "provider_id": "SM1" } }
```

`kind` is snake_case (3–64 characters); `provenance` is one of `user_confirmed`, `user_reported`, `system_generated`, `estimated_or_unavailable`.

### `POST /journeys/{id}/sos`

```json
{ "note": "Said 'help' on the call" }
```

Body optional. Only `scheduled`, `active` and `escalated` journeys accept it (otherwise `409`). Records the SOS on the journey and emits `sos.requested`. A repeat within 60 s is logged (`folded: true`) but emits no second event. It **does not** contact anyone or change the journey's status: deciding whether to escalate is up to you.

```json
{ "recorded": true, "message": "SOS recorded." }
```

## Stream events

Every outbox row is one event. The same JSON comes from `GET /outbox` (`payload`) and from the Redis relay (below).

| Field | Notes |
|---|---|
| `event_id` | The outbox row `id`. Dedupe on it: delivery is at least once. In `GET /outbox` it is the item's `id`. |
| `type` | `checkin.due`, `journey.updated`, `journey.cancelled`, `checkins.rescheduled` or `sos.requested` |
| `journey_id` | uuid |
| `check_in_id` | uuid, only on `checkin.due`; otherwise `null` |
| `version` | `journeys.version` when the event was written |
| `occurred_at` | ISO 8601, UTC |
| `attempt` | Attempt to dial, only on `checkin.due` (0 first call, 1 first retry, ...); otherwise `null` |

Events carry ids and a version, never journey details: re-read `call-context` before acting. Fields are only ever added.

**Redis Streams (when `REDIS_URL` is set).** The API's relay copies undelivered rows, oldest first, to `voice:sos` (`sos.requested`) or `voice:checkins` (everything else), roughly once a second, and marks a row delivered only after Redis accepted it. If Redis is down the rows wait in Postgres. Stream fields are the table above as strings (`null` is an empty string). `checkin.due` is written by the scheduler once per `(check_in_id, attempt)`; if a claim lease expires, the check-in goes back to `pending` without a new event, so keep polling `/checkins/due`.

## Outbox

### `GET /outbox?after=<id>&limit=100`

`limit` 1–500. Ordered by `id`; keep the last `id` you processed and pass it as `after`.

```json
[
  { "id": 125, "topic": "checkins.rescheduled", "payload": { "type": "checkins.rescheduled", "journey_id": "bcf00a25-…", "check_in_id": null, "version": 3, "occurred_at": "…", "attempt": null }, "created_at": "…" },
  { "id": 126, "topic": "sos.requested", "payload": { "type": "sos.requested", "journey_id": "bcf00a25-…", "check_in_id": null, "version": 3, "occurred_at": "…", "attempt": null }, "created_at": "…" },
  { "id": 127, "topic": "checkin.due", "payload": { "type": "checkin.due", "journey_id": "bcf00a25-…", "check_in_id": "60295266-…", "version": 3, "occurred_at": "…", "attempt": 1 }, "created_at": "…" }
]
```

| Topic | When | What to do |
|---|---|---|
| `checkin.due` | A check-in is due, or a retry is due | Claim it (see the loop) |
| `journey.updated` | Any change to a journey (status, ETA, contact…) | Re-read `call-context` before the next call |
| `checkins.rescheduled` | Future check-ins were replaced (ETA, interval, pause) | Drop any queued call for a check-in that's now `superseded` |
| `journey.cancelled` | Traveller cancelled | Place no more calls for it |
| `sos.requested` | SOS from the web or a call | Decide whether to escalate |

The cursor can skip an id: ids come from a sequence, so a transaction that commits late can land behind a cursor you've already moved past. That's why step 3 of the loop re-reads `call-context` before every call; the outbox is an early warning, not the source of truth.
