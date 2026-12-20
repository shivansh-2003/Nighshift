# NightShift process flow: how to read the diagram

Companion to [`nightshift-process-flow.excalidraw`](nightshift-process-flow.excalidraw) and its render [`nightshift-process-flow.png`](nightshift-process-flow.png).

The diagram tells one story, top to bottom: a traveller says "I'm leaving", NightShift calls her on a schedule while she travels, and the story ends at "I'm home". Two services take part:

- **Web app service**: FastAPI, Pipecat (browser voice), Postgres. It owns users, journeys, check-ins and every rule.
- **Calling service**: a separate service that places Twilio phone calls. It reads journeys and writes call outcomes back through `/internal/v1`. It never edits journey fields directly.

## Visual legend

| Look | Meaning |
|---|---|
| Solid blue rounded box | A step a service performs (API call, function) |
| Light blue box | Infrastructure or a pipeline stage |
| Purple box | LLM or voice agent |
| Yellow diamond | A decision |
| Green | Safe outcome or happy path |
| Pink / red | Missed call, escalation, safety rule |
| Orange | What the traveller says or does, or a wait |
| Dark box with green text | Example JSON, config or code |
| **Dashed border** (Section 4b) | **Proposed**: agreed in the project chat, not in the build spec yet |

---

## The whole process at a glance (top strip)

Eight steps, each labelled with the section that explains it:

1. **Set up profile + trusted contacts** (Section 1)
2. **Describe the journey** by voice or form (Section 2)
3. **Valid? Tap to confirm** (Section 3)
4. **Schedule check-in calls** (Section 3)
5. **Outbound call: "Are you safe?"** (Section 4)
6. **Outcome?** If safe, wait for the next check-in and loop back to step 5. If missed, go to step 7.
7. **Retry, then escalate** to the trusted contact (Section 4)
8. **"I'm home"**: journey completed. The traveller can say this at any time, which jumps straight to step 8.

---

## 1. Setup: who the traveller is and who NightShift should call

**Sign-in (FastAPI owns auth).** `POST /api/v1/auth/sign-up` with email, password and display name. Passwords are hashed with Argon2 behind an `AuthProvider` interface. Sign-in returns a 15-minute access JWT and a 30-day refresh token in HttpOnly, Secure, SameSite=Lax cookies; the refresh token rotates and is stored hashed in `auth_sessions`. CSRF uses a double-submit header and sign-in is rate limited. Phones are stored in E.164. SMS OTP comes later (Twilio India has no voice OTP).

**Safety profile (Postgres rows).**
- `users`: timezone, preferred language (en or hi), notification channels, escalation preference (`sms_then_call`), location sharing default.
- `emergency_contacts`: name, E.164 phone, relationship, aliases (for example "didi"), priority, consent status (NULL in this build; iteration 4 adds acceptance). Soft delete, and a 409 if the contact guards a live journey.
- Spoken name matching ("call my didi"): exact name, then relationship, then alias, then fuzzy. Below the threshold the bot asks which one. A contact is escalation-eligible while consent is NULL.
- `journey_defaults` (one row per user): interval 15 min, 3 check-ins, 2 retries, 3 min retry gap, default contact, share location.

**Rule:** defaults are copied onto each journey, so editing them never changes a live journey. The diagram also warns about two numbers people confuse: "call me every 15 minutes" is `checkin_interval_min`, and "if I don't answer after 2 attempts" is `retry_attempts`.

---

## 2. Describe the journey by voice: one sentence becomes a draft

The traveller taps "Speak instead" and says something like "I'm going from my office to home. It usually takes 45 minutes. Call me every 15 minutes. If I don't respond after two attempts, notify my sister and share my last known location."

**Pipeline (left to right):** browser mic (Pipecat client-js / client-react) > `POST /voice/sessions` (one-time 60 s token, purpose `create_journey`) > `WS /ws/voice` (FastAPIWebsocketTransport, 16 kHz Protobuf) > Silero VAD + smart turn detection > STT Sarvam `saaras:v4` in codemix mode > user context aggregator > LLM `gpt-6-luna` via OpenAILLMService > TTS Sarvam `bulbul:v4-flash` > speaker > assistant context aggregator. It is a cascaded STT > LLM > TTS pipeline because the LLM has no realtime speech API. Providers are swapped with one `.env` variable. RTVI and OpenTelemetry send traces to Langfuse. A session ends after 90 s of silence or 10 min total, and the draft survives so the form can finish it.

**LLM tool calls** (handlers call `app/domain`, never the DB): `get_traveller_context`, `update_journey_draft`, `resolve_time`, `request_on_screen_confirmation`, `propose_journey_changes`, `revert_last_change`, `request_sos`.

**On screen:** the DraftJourneyCard fills in live from `draft_updated` messages. Those messages are hints only; on reconnect the page re-reads REST, which is the source of truth. The bot only asks for what is missing. **A spoken "yes" never confirms the journey: the traveller must tap Start journey.** The form posts the same draft if she skips voice.

---

## 3. Confirm and schedule: rules decide whether the journey can start

Tapping Start journey sends `POST /journeys/{id}/confirm` with `If-Match: <version>`. Three gates, in order:

1. **missing_fields empty?** If not, the bot or form asks for the field.
2. **Escalation contact eligible?** If not, blocked until a trusted contact is added.
3. **Another journey active?** If yes, 409 (only one active journey per user).

Then `confirm_journey()` runs in one transaction: copy settings, generate `check_ins`, write a `journey_confirmed` event, bump the version. If `start_at <= now` the journey is **active**; otherwise it is **scheduled**, and a 30 s Postgres-backed ticker activates it later (no in-memory timers).

**State machine:** draft > scheduled > active > completed, with cancelled and escalated branches. A draft auto-expires after 30 min. Only the calling service moves a journey to escalated, via the internal API. An escalated journey can still be completed or cancelled. Every transition writes a `journey_events` row.

**Check-in schedule example:** leave 10:00 PM, 45 min trip, every 15 min x 3, so calls at 10:15, 10:30 and 10:45, capped at 11:00. `due_at[i] = start_at + i * interval`. Retries (10:33, 10:36 if #2 is missed) belong to the calling service and are **not** rows in `check_ins`.

**Recompute rules:** extending the ETA supersedes future pending rows and spreads the remaining count over the new window; "don't call me for 20 min" moves due rows to the end of that window; complete or cancel skips pending rows.

---

## 4. Check-in calls and escalation

The calling service talks only to `/internal/v1`, using a service bearer token (two accepted, for rotation).

**Main loop:** `GET /checkins/due?before=now` (active journeys only, and it also pulls `GET /outbox`) > `POST /checkins/{id}/claim` with a lease (`FOR UPDATE SKIP LOCKED`; 409 if another worker has it; an expired lease returns it to pending) > re-read `call-context` and **skip if the journey is no longer active or the check-in was superseded** > `POST .../started {call_sid}` > Twilio outbound call ("Hello! This is NightShift. I'm checking in on your journey home. Are you safe?").

**Outcomes** (four distinct, never merged, none proves danger on its own): `confirmed_safe` (wait for the next check-in), `help_requested` (SOS, skips retries), `no_answer`, `unreachable`, `failed`, `uncertain`. Every result is written back with `POST /checkins/{id}/outcome`, idempotent on (id, attempt, status).

**Retries:** if `attempt < retry_attempts`, wait `retry_gap_min` and call again. When retries are used up: `POST /journeys/{id}/escalate` (reason `missed_checkins` or `sos`) > SMS to the contact (journey, ETA, last known location only if authorised) > if the preference is `sms_then_call`, a voice call to the contact where an assistant explains the timeline. Each step appends a note event.

**A change spoken during the call** ("I'm safe, stuck in traffic, give me 20 more minutes") goes to `POST /internal/v1/journeys/{id}/changes` with source `voice_call`, using the same change set and domain function as the web (Section 5).

**Safety rules banner:** a missed call, a GPS deviation or a still phone is never proof of danger. Unavailable location is never shown as confirmed. Never claim responders were dispatched unless a real integration confirms it.

---

## 4b. Inside the voice service (proposed, new)

This section was added on 20 Dec 2026. Everything with a dashed border is **proposed** and not in the build spec yet; solid boxes are the spec's existing Section 4 endpoints. The Mermaid versions are in [`voice-service-layer-mermaid.md`](voice-service-layer-mermaid.md).

- **A. Event-driven trigger.** A journey change writes an `outbox_events` row in the same commit. An outbox relay publishes it, and a scheduler publishes `checkin.due` when `due_at` arrives, into Redis Streams (`voice:sos` read first, then `voice:checkins`). Voice workers read through a consumer group, pass a concurrency gate, then claim and re-check with the existing internal API, place the call, post the outcome and ack the stream entry. Every event carries `event_id, type, journey_id, check_in_id, version, occurred_at`, and a repeated `event_id` is acked and ignored. A **sweeper** every 30 to 60 s calls `GET /checkins/due` and claims anything the stream missed; because it uses the same claim, there is never a double call.
- **Queue vs polling, in plain words.** The queue is a doorbell that rings the moment a call is due. Polling is checking the mailbox every 30 to 60 s in case the bell was missed. NightShift uses both.
- **B. Session cache.** Redis hash `session:{call_sid}`, loaded once from call-context before dialling, expiring about 15 minutes after the call ends. It holds user, journey, call and contact fields plus live state (transcript, detected intent, agent step, help-asked flag). The call agent reads it every turn. **Consent and journey status are re-read from the API at escalation time, never trusted from the cache.**
- **C. Call lifecycle and retries.** Twilio status callbacks and answering machine detection map to the spec's outcomes: completed with a human goes to the conversation outcome; no-answer, busy and voicemail count as `no_answer`; failed is `failed`. Then the retry policy, then escalation (SMS, then call). SOS skips retries.
- **D. Mid-call updates.** A `journey.updated` or `journey.cancelled` event during a call reaches the worker holding that call. Cancelled ends the call politely (outcome skipped); updated refreshes the cache so the agent uses the new ETA on its next turn.
- **E. Concurrency and rate limits.** A global semaphore caps parallel calls, a per-user lock allows one active call per traveller, and pacing spaces calls and retries to avoid carrier spam blocks. With no free slot, the event stays unacked and is retried. SOS jumps the queue but still takes the per-user lock.
- **Write rule banner.** All writes go through `/internal/v1` with `Idempotency-Key = call_sid + action`, retried locally with backoff if the API is down; escalation retries every few seconds and is never dropped. The voice service has shared read access to the DB at most.

---

## 5. Change a live journey: one sentence can carry several changes

From the active journey page ("Speak a change"), the form, or the check-in call, everything calls `propose_changes(user, journey_id, cs, source, base_version)`. Example: "Give me 20 more minutes, and if I don't answer, call my sister" becomes a `JourneyChangeSet` with `extend_eta` and `set_escalation_contact`.

**Confirmation policy:**
- Applied at once (still undoable): `extend_eta`, `set_arrival`, `report_route_change`, `report_travel_mode`.
- Needs confirmation: `change_destination`, `pause_checkins`, `set_checkin_interval`.
- Always confirmed: contact changes and `share_location` (held as one proposal, expires in 5 min).
- Complete or cancel: "Just to confirm, you've arrived and I should stop checking in?"

On apply, in one transaction: recompute check-ins, write a `journey_events` row, bump the version, write a `checkins.rescheduled` outbox row (the calling service picks it up), and push an SSE update to the dashboard. A version mismatch returns 409 with the current journey. Undo uses `revert_last_change()`. A travel-mode or route change is recorded only; it never completes, starts or escalates a journey.

---

## 6. The record: append-only journey_events become the incident timeline

Events are never updated, only appended. Each row has kind, provenance, actor, a one-sentence summary (later spoken to the trusted contact), data and journey version. The example timeline runs from `journey_confirmed` at 22:00 through a safe check-in, an ETA extension, a missed check-in with two retries, escalation, an "unavailable" location (never shown as confirmed), the SMS to Priya, and `journey_completed` at 22:55.

Provenance is kept apart: `user_confirmed`, `system_generated`, `user_reported`, `estimated_or_unavailable`. On complete or cancel, every pending or claimed check-in becomes skipped, and later outcomes are stored but never change the journey status. Every query is scoped by `user_id` (cross-user reads return 404).

---

## Rendering note

The PNG was re-rendered on 20 Dec 2026 at 2x scale. The previous PNG had been cut off after Section 3, so Sections 4 to 6 were blank in it; the new render shows the whole diagram.
