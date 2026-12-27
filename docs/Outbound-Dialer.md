# NightShift voice service: Outbound Dialer

**Version:** v1, 25 Dec 2026
**Status:** D1 to D5 are built in `voice-service/` and tested with a fake Twilio; no real phone has been called yet. The web app changes in §8 and the `call_attempts` table are not built. **Where this design and the code differ, §2.3 says how and the code wins**; the sample code in §12 is kept as the original design.
**Scope:** placing a Twilio call, joining it to the voice pipeline, tracking it until it ends, and recording the result so that a crash or retry never loses a call or places it twice. What is said on the call belongs to [`Agent-Processing-Layer.md`](Agent-Processing-Layer.md) and [`Audio-Processing-Layer.md`](Audio-Processing-Layer.md).
**Builds on:** [`NightShift-Microservice-Split.md`](NightShift-Microservice-Split.md) (cited as "split §n"), [`INTERNAL_API.md`](INTERNAL_API.md), the [Pipecat outbound example](https://github.com/pipecat-ai/pipecat-examples/tree/main/twilio-chatbot/outbound) and the [Pipecat Twilio guide](https://docs.pipecat.ai/pipecat/telephony/twilio-websockets).

---

## 1. Short answer: how the dialer persists

"How should the dialer persist" is read here as: what it must store, where, and how a call's state survives crashes and retries.

1. **Postgres holds the truth, and only the web app writes it.** The dialer reports through `/internal/v1`: claim, started, outcome, escalate, events.
2. **Redis holds the dialer's working state (new):** one small record per dial, plus one per running escalation. It exists so another worker can finish what a crashed one started.
3. **The process holds only the live call:** websocket, audio pipeline, conversation. If the process dies, that conversation is lost and the attempt is closed as `failed` or `uncertain`, then retried.
4. **Twilio is the witness.** When our records are unclear, ask Twilio whether the call exists and how it ended.

The rule that makes this work: **write down the intent before every step that can't be undone** (dialling, escalating, texting), and give each step a fixed id so that repeating it is harmless.

---

## 2. What exists and what is missing

| Piece | State |
|---|---|
| Due check-ins, claim with lease, retry timing, outcome, escalate, idempotency keys, Redis relay | Built in `web-service` |
| Contact alert call: audio and agent joined | Built: `ContactCall` in `voice-service/call.py`. Accepts `transport="twilio"` and then runs at 8 kHz |
| Voicemail handling from Twilio's result | Built: `on_amd_result()` in `audio/pipeline/control.py`, called by `dialer/webhooks.py` |
| Writing agent results to the journey log | Built: `NightShiftApi.event` in `dialer/api.py`. The older `EventWriter` in `agent/writeback.py` is no longer used |
| Check-in call to the traveller | Built: `agent/checkin/`, `CheckInCall` in `call.py` |
| Placing one call by hand, phone websocket with signature and one-time token | Built: `voice-service/phone.py` (§2.1) |
| Twilio status and voicemail webhooks, dial records, recovery, trigger consumer, SMS | Built: `voice-service/server.py` and `dialer/` (§2.3) |
| `checkin.exhausted`, `escalation_preference` in call-context, `call_attempts` | **Missing** in `web-service` (§8). Until then, losing Redis can lose an alert that is still owed |

The first phone call is the **contact alert**, because its conversation already works in the browser (§10).

### 2.1 Place a call today

`voice-service/phone.py` is step D1 of §10. One command starts the server, dials the number you give it, and stops when the call ends. The person who answers hears the dummy contact alert: they play Priya, and the alert is about Asha.

**Once:**

1. In the repo's root `.env`, fill in `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_FROM_NUMBER` (your Twilio number in `+` format). `OPENAI_API_KEY` and `ASSEMBLYAI_API_KEY` must be there too.
2. In the Twilio console, allow the country you are calling under Voice Geographic Permissions. The account must be upgraded: a trial blocks `<Stream>`, which carries the call audio (§9).
3. Install [ngrok](https://ngrok.com/download) and sign in to it.

**Each time:**

```sh
ngrok http 7860                      # terminal 1: prints your public https:// address

cd voice-service                     # terminal 2
uv run --no-project --python 3.12 --with-requirements requirements.txt \
    python phone.py +919876543210 --url https://your-name.ngrok-free.app
```

- Use the ngrok address, not `localhost`: Twilio can't reach your laptop directly. Set `VOICE_PUBLIC_URL` in `.env` to leave `--url` out.
- Nothing has to be configured on the Twilio number. The call itself carries the address.
- `bot.py` uses the same port, so stop it first, or pass `--port` and give ngrok the same port.
- Ctrl-C hangs up. The log is `voice-service/logs/phone_*.log`.

| It prints | Meaning |
|---|---|
| `doesn't lead to this server, so I didn't dial` | ngrok isn't running, or the address or port is wrong |
| `Twilio refused: ... (error ...)` | Twilio rejected the call: usually a country not enabled, a wrong number, or a wrong SID or token. The link explains the code |
| `Refused a connection without a valid Twilio signature` | `TWILIO_AUTH_TOKEN` isn't the token of the account that placed the call |
| `Call status: busy`, `no-answer` or `failed` | The call ended without a conversation |
| `answered but its audio never reached this server` | Twilio couldn't open the websocket. Check that the account is upgraded, then the Twilio console's logs |

**What it does not do yet:** save anything outside its log file, retry, use Twilio's voicemail detection (only the transcript check runs), or start from a journey in the web app. Those are D2 to D5. It was tested with a simulated Twilio connection; the first real call is still to be made.

### 2.2 Against the iteration 3 requirements

From [`feature.md`](feature.md), "Real phone calls":

| Requirement | State in `voice-service` |
|---|---|
| 1. Scheduled outbound check-in calls | Built |
| 2. Distinct call outcomes | Built: `dialer/results.py` |
| 3. Retry policy | Built: the web app times retries, the dialer calls again |
| 4. Escalation SMS to the contact | Built |
| 5. Escalation call to the contact | Built |
| 6. Manual SOS | Built: goes straight to the contact |
| 7. English plus one more language | English only |
| 8. Honest emergency messaging | Built: fixed scripts plus a filter on what the model says |

---

### 2.3 The service as built

```bash
cd voice-service
uv run --no-project --python 3.12 --with-requirements requirements.txt python server.py
```

It needs the Twilio, OpenAI and AssemblyAI keys, plus `VOICE_PUBLIC_URL`, `REDIS_URL`, `INTERNAL_API_URL` and `INTERNAL_API_TOKEN` (see `.env.example`). The web app needs the same `REDIS_URL`, or it sends no events. Unless `APP_ENV=production`, only numbers in `DIAL_ALLOWLIST` are called or texted.

| File | Does |
|---|---|
| `server.py` | Puts the parts together; the loops |
| `dialer/line.py` | TwiML, stream signature and limits, shared with `phone.py` |
| `dialer/store.py` | Dial records in Redis |
| `dialer/place.py` | Everything asked of Twilio: call, find a lost call, hang up, text |
| `dialer/checkins.py` | A check-in from "due" to its recorded outcome |
| `dialer/escalate.py` | Text and call the contact. The text is moving to the web app, which already sends its own ([design](Emergency-Coordination-Technical-Design.md) §6.5) |
| `dialer/webhooks.py`, `stream.py` | What Twilio sends us: progress, voicemail result, audio |
| `dialer/results.py`, `finish.py` | One result per call; catching up after a crash |
| `dialer/consumer.py`, `api.py` | Events from Redis; the web app's internal API |
| `agent/checkin/` | The check-in conversation |

Where the code differs from the design below:

- **One live call per person, not per journey** (`calls:live` replaces `slot:calls` and `lock:journey`). A journey lock would hold back the contact's alert while the traveller's call is up. The limit on simultaneous calls applies to check-ins only.
- **No `voice:writeback` queue.** Every write belongs to an open dial or escalation, which is retried until it is accepted.
- **The finaliser doesn't wait.** The status callback, the end of the conversation and the reconciler each call it; whoever comes when everything is known finishes.
- **Escalations are per reason** (`esc:{journey_id}:{reason}`). An SOS pressed after an earlier alert is over alerts again; one pressed while it is running doesn't.
- **`help_requested` on a check-in** is sent to the API as `sos`, but the contact is told "asked NightShift for help", not "pressed the SOS button".
- **A time limit is supported but not sent by the web app yet:** with `retry_policy.time_limit_min`, a missed check-in alerts the contact if the next call would start later than that after the check-in was due.
- **The contact is tried three times**, 2 minutes apart, then `contact_not_reached` is logged. A failed text is logged as `contact_sms_failed` and doesn't stop the call.
- **The check-in uses no model** (27 Dec 2026). It is "safe" only if every word is known and harmless; otherwise the bot asks again. A plain cry for help alerts at once. After danger words, only a clear "no" to "Do you need help?" counts as safe, and hanging up counts as help.

Not built: finishing live calls before a restart (they are cut after 20 s, then retried), sharing `live` between several processes, a Render entry in `render.yaml`.

---

## 3. What we take from the Pipecat example, and what we change

| Pipecat example | NightShift | Why |
|---|---|---|
| Public `POST /dialout` with no login, any number | No public dial endpoint. Calls start from the trigger consumer, or a local script while testing | Anyone who finds the URL could place calls on your account |
| Twilio fetches TwiML from `/twiml` | TwiML sent inline in `calls.create(twiml=...)`, as the Pipecat guide shows | One less public endpoint, and one less request that can fail while the phone rings |
| Phone numbers passed as stream parameters | Only `dial_id` and a one-time `token` | No personal data in the stream; the bot loads the context itself |
| No status callbacks | Status callbacks and voicemail detection | A call nobody answers never opens the websocket, so the bot can't report it |
| Nothing stored | The dial record in §5 | Crash recovery |
| Twilio client run in a thread | Same | The client is blocking and would freeze the audio of live calls |
| 8 kHz in and out, automatic hang-up | Same, already set in `audio/` | `TwilioFrameSerializer` hangs up when the pipeline ends |

---

## 4. One call, step by step

`dial_id` names one intended call and is the same however often a step is repeated:

- check-in: `ci:{check_in_id}:{attempt}`
- contact alert: `ca:{journey_id}:{contact_id}:{n}`

```mermaid
sequenceDiagram
    autonumber
    participant W as Dialer
    participant A as Web /internal/v1
    participant R as Redis
    participant T as Twilio
    participant P as Phone

    W->>A: POST /checkins/{id}/claim (lease 60 s)
    A-->>W: 200 with attempt (409: stop)
    W->>A: GET /journeys/{id}/call-context
    Note over W: skip unless the journey is active and the check-in is claimed
    W->>R: create dial:{dial_id}, state = intent
    W->>T: calls.create(inline TwiML, callback URLs with dial_id)
    T-->>W: call_sid
    W->>R: state = dialled, call_sid
    W->>A: POST /checkins/{id}/started {call_sid}
    T->>P: ring
    T->>W: POST /twilio/status/{dial_id}: ringing, answered
    T->>W: WS /ws/twilio, start message with dial_id and token
    W->>R: check the token, state = streaming
    W->>P: conversation (audio and agent layers)
    T-->>W: POST /twilio/amd/{dial_id}: human or machine
    W->>T: hang up when the pipeline ends
    T->>W: POST /twilio/status/{dial_id}: completed
    W->>A: POST /checkins/{id}/outcome
    W->>R: state = written
```

A contact alert call skips claim, started and outcome, because no check-in belongs to it. Its result is a `contact_called` journey event.

### 4.1 The `calls.create` request

| Parameter | Value | Note |
|---|---|---|
| `to` | From `call-context`, read just before dialling | Never from Redis or an event |
| `from_` | `TWILIO_FROM_NUMBER` **(new)** | Must be a non-Indian number when calling India |
| `twiml` | `<Connect><Stream url="wss://.../ws/twilio">` with parameters `dial_id` and `token` | TwiML max 4,000 characters; each parameter's name plus value under 500; the stream URL can't carry a query string. Don't also send `url`, or Twilio ignores `twiml` |
| `status_callback` | `/twilio/status/{dial_id}` | |
| `status_callback_event` | `initiated`, `ringing`, `answered`, `completed` | By default Twilio sends only `completed` |
| `machine_detection` | `Enable` | |
| `async_amd` | `true` | Otherwise the person hears silence while Twilio decides |
| `async_amd_status_callback` | `/twilio/amd/{dial_id}` | A separate callback from the status one |
| `timeout` | 30 s (proposed) | Ring time. Twilio's default is 60 s |
| `time_limit` | The preset's `max_call_duration_s` plus 60 s | Stops a stuck call from running on |

### 4.2 Endpoints (new)

Only `WS /ws/twilio` exists so far, in `phone.py`. Until the callbacks exist, `phone.py` asks Twilio for the call's status every second.

| Endpoint | Job | Protection |
|---|---|---|
| `POST /twilio/status/{dial_id}` | Record call progress, start the finaliser (§6) | `X-Twilio-Signature` |
| `POST /twilio/amd/{dial_id}` | Pass `AnsweredBy` to `audio.on_amd_result()` | `X-Twilio-Signature` |
| `WS /ws/twilio` | Run the call | `X-Twilio-Signature` and the one-time token |

Webhooks answer quickly and do the work afterwards; Twilio's voice webhooks time out at 15 seconds. Behind ngrok or Render, check the signature against the public URL, not the internal one. For the websocket, `phone.py` checks the exact `wss://` address given in the TwiML.

### 4.3 Joining the websocket to `ContactCall`

`ContactCall` needs the call-context when it is built, and `create_transport` needs `call.audio.transport_params()`. The order is therefore:

1. Check Twilio's signature, accept the websocket and call `parse_telephony_websocket(websocket)` to get `call_id` and the parameters in `body`.
2. Check `dial_id` and `token` against Redis (`phone.py` has one call per process, so it checks a token kept in memory). Close the socket if they don't match or the token was used.
3. Read a fresh `call-context` (`phone.py` uses the dummy one) and build `ContactCall(..., callId=call_sid, transport="twilio")`.
4. Call `create_transport(...)`, then `call.run(transport)`.

Reading the handshake in step 1 is safe: Pipecat 1.19 caches the result, so step 4 doesn't read it twice.

---

## 5. What is stored, and where

### 5.1 Postgres, through the internal API (exists)

| Data | Where | Written by |
|---|---|---|
| Check-in status, `attempt`, `call_sid`, lease | `check_ins` | claim, started, outcome |
| Raw Twilio status, `AnsweredBy`, SIP code, short summary | `check_ins.outcome_detail` | outcome |
| Everything that happened, for the dashboard | `journey_events` | outcome, escalate, events |
| Escalated or not | `journeys.status` | escalate |

`check_ins` has one row per check-in, so a retry overwrites the previous attempt. Contact calls have no row at all, only events.

**Recommended addition (new, web app side): a `call_attempts` table**, one row per dial for both call types: `dial_id` (unique), `journey_id`, `check_in_id` (nullable), `contact_id` (nullable), `purpose`, `attempt`, `call_sid`, `status`, `answered_by`, `started_at`, `ended_at`, `detail`. It settles the open "per-attempt history" question in `Backend-Progress-Review.md` §4 and gives contact calls a durable home. The first test calls don't need it. Add it before real escalation calls.

### 5.2 Redis, owned by the dialer (new)

| Key | Holds | Expires |
|---|---|---|
| `dial:{dial_id}` | purpose, journey, check-in, attempt, contact id, `state`, `call_sid`, `worker_id`, `intent_at`, hash of the stream token, last callback sequence number, Twilio status, `answered_by`, agent result | 24 h after `written` |
| `dials:open` | Sorted set of unfinished dials, scored by when to check them next | Entry removed at `written` |
| `esc:{journey_id}` | reason, contact id, `step`, message SID, number of contact calls made | 24 h after done |
| `escs:open` | Unfinished escalations, scored like `dials:open` | Entry removed when done |
| `seen:{event_id}` | Stream event already handled | 24 h |
| `slot:calls`, `lock:journey:{id}` | Concurrency limit; one live call per journey | A little over the longest call |
| `voice:writeback` | API writes waiting to be retried | When delivered |

- **No phone numbers and no transcripts in Redis.** Numbers are read from `call-context` right before dialling.
- **Redis must be a paid instance with "Journal + Snapshot" persistence.** Render states this can lose about the last second of writes; free instances lose everything on restart. `render.yaml` already asks for a paid plan and `noeviction`.
- **Set `seen:{event_id}` after the event is handled, not before.** Split §5.1 sets it first, so a worker that crashes in between would cause the redelivered event to be dropped. The claim already prevents double calls.
- **The split doc's `voice:retries` set is no longer needed.** The web app now times retries itself and sends a new `checkin.due` with the next `attempt`.
- **The lock is per journey, not per user** as in split §5.2, because `call-context` has no `user_id`. A user can have only one active journey anyway.

### 5.3 In memory

The websocket, the Pipecat pipeline and the LangGraph state (`InMemorySaver`). A dropped conversation can't be resumed because the phone line is gone too. The split doc's `session:{call_sid}` cache can wait until there is more than one worker.

---

## 6. Dial states and outcomes

```mermaid
stateDiagram-v2
    [*] --> intent: saved before calls.create
    intent --> dialled: call_sid received
    dialled --> ringing
    ringing --> answered
    answered --> streaming: websocket open, token accepted
    dialled --> ended: failed
    ringing --> ended: busy, no-answer
    answered --> ended: stream never opened
    streaming --> ended: completed
    intent --> ended: Twilio refused the request
    ended --> written: result accepted by the web app
    written --> [*]
```

States only move forward. Callbacks can arrive late, twice or out of order, so compare Twilio's `SequenceNumber` and ignore anything older than what is stored.

### 6.1 One finaliser decides the result

The agent and Twilio both report the end of a call. The API keeps the first result for an attempt and refuses a different one with `409`, so exactly one piece of code may post it:

1. The agent saves its result to `dial:{dial_id}`.
2. Twilio's final status starts the finaliser.
3. If the agent's result is there, post it. If the stream had opened but there is no result, wait up to 20 s (the agent allows itself 8 s to finish writing), then use the table below.

| What happened | Check-in outcome | `contact_called` result |
|---|---|---|
| Agent has a result | `confirmed_safe`, `help_requested` or `uncertain` | The agent's result |
| `no-answer`, `busy` | `no_answer` | `no_answer` |
| `AnsweredBy` is `machine_*` or `fax` | `no_answer` | `voicemail` |
| `failed`, SIP code 404 | `unreachable` | `failed` |
| `failed`, anything else | `failed` | `failed` |
| `completed`, stream never opened | `failed` | `failed` |
| `completed`, stream opened, no agent result | `uncertain` | `failed` |
| Traveller has no phone number saved | `unreachable`, nothing dialled | not applicable |

None of these results alone means the traveller is in danger. Keep them distinct (split §6.3).

For answered contact calls, `EventWriter` already posts `contact_called` with the key `{call_sid}:contact_called`. The finaliser uses the same key for calls that never reached the agent, so the two can't both be recorded. A `422` on that key means the agent's version is already stored: treat it as done.

---

## 7. Crashes and retries

### 7.1 Never call twice

**Twilio's Call API documents no idempotency key.** If `calls.create` times out, the phone may or may not be ringing. So:

1. Save `intent` first.
2. If the reply is lost, wait for a status callback. Its URL contains `dial_id`, so it supplies the missing `call_sid` even to a different worker.
3. If none arrives within about 15 s, list Twilio calls to that number since `intent_at`.
4. Found: adopt that `call_sid` and continue. Not found: it is safe to dial again with the same `dial_id`.

The same check runs whenever a claim returns an attempt that already has a `dial:` record.

### 7.2 Crash table

A **reconciler (new)** runs every 15 s over `dials:open` and `escs:open`.

| Crash happens | What recovers it |
|---|---|
| After claim, before intent | The lease expires and the web app sets the check-in back to `pending`. No new event is sent, so the **sweeper polling `/checkins/due` is required** |
| After intent, before `call_sid` is saved | §7.1 |
| After `call_sid`, before `started` | The callback handler or reconciler posts `started`. If the lease ran out, claim again and then post it. If another worker holds the claim, hang up our call |
| During the conversation | The websocket drops and Twilio ends the call. The reconciler posts `uncertain` and the web app schedules the retry. On the last attempt it runs §8 instead |
| After the call, before the outcome is written | The reconciler reads the final status from Twilio and posts the outcome |
| Redis is lost | The web app marks a call with no outcome as `failed` after 15 minutes and retries it. **Open escalations are not recovered**, see §8 |
| Web app is down | Writes wait in `voice:writeback`. No new calls, because claims fail |

### 7.3 Idempotency keys

| Write | `Idempotency-Key` |
|---|---|
| claim | A new UUID for each claim decision, reused only when resending that same request |
| started, outcome, events | `{call_sid}:{action}`, or `{dial_id}:{action}` when Twilio refused the call and there is no SID |
| escalate | None. The endpoint is already safe to repeat, and a stuck key would block an escalation |

Don't build the claim key from the check-in id: the server replays the stored `200` for 24 hours, so a later claim would appear to succeed when it hadn't.

If the web app crashes mid-request, that key answers `409` "still running" for up to 24 hours (review §4, item 3). Until that is fixed, check the check-in's status in `call-context` when this `409` persists.

### 7.4 Retries at each level

| Level | Rule |
|---|---|
| Twilio request: `429` | Not placed. Back off and retry inside the lease |
| Twilio request: `5xx` or timeout | Unknown. Follow §7.1 |
| Twilio request: other `4xx` (bad number, country not enabled) | Post `failed` with Twilio's error code, and alert: this is usually configuration |
| Call missed | The web app owns this: `retry_attempts` and `retry_gap_min`, announced by a new `checkin.due` |
| API write | Exponential backoff. Escalation writes retry every few seconds and never give up |

---

## 8. Escalation

The dangerous crash is the one between "we know something is wrong" and "someone was told". Today, if the dialer posts `help_requested` or the last missed attempt and then dies, **nothing announces that an escalation is still owed**. The progress review found this for used-up retries. `help_requested` has the same gap, because that outcome is never retried.

**Fix in the dialer: escalate first, then record the outcome.**

1. Save `esc:{journey_id}` with step `decided`.
2. Read a fresh `call-context`. Stop if the journey is completed or cancelled, or if the contact's consent is anything other than `null` or `accepted`; log `escalation_skipped`.
3. `POST /escalate` with `sos` when help was requested, or `missed_checkins`. Repeating the same reason is harmless. On a `409`, re-read the journey. If it is `escalated` (for another reason), continue. If it is still `scheduled`, the API refuses to escalate it even though it accepts an SOS there: carry on with steps 5 and 6 so the contact is still told, and settle this rule with the web app.
4. Post the check-in outcome.
5. Send the SMS, save its SID, log `contact_sms_sent`.
6. Place the contact call (§4) if the traveller's preference is `sms_then_call`.
7. Mark the escalation done.

The step number is saved after each step, so the reconciler resumes at the right place. SMS has the same lost-reply problem as calls; for an alert, prefer a possible second text over none.

**Fix in the web app (new, needed before real travellers):** a backstop for when Redis is lost, or the web app itself marks the last attempt `failed`.

- a `checkin.exhausted` event when the last attempt is missed on an active journey;
- the same signal for `help_requested` on a journey that isn't escalated;
- a way to list `escalated` journeys that have no `contact_sms_sent` or `contact_called` event.

**Also missing from `call-context`:** `escalation_preference`. It exists on the user, but the dialer can't see it, so step 6 can't be decided yet.

---

## 9. Limits, safety and configuration

**Calling rules**

- New Twilio accounts can start **one call per second**; extra calls queue at Twilio. Pace on our side so SOS calls go first.
- **India:** calls must come from a non-Indian number, voice OTP is not allowed, and many short calls can trigger carrier blocks. India must be enabled under Voice Geographic Permissions, or Twilio returns error 21215.
- **Trial accounts can't be used, not even for the test call.** [Twilio's trial rules](https://www.twilio.com/docs/usage/trials/try-out-voice) block `<Stream>`, which carries the call audio to the bot. They also limit calls to 5 verified numbers in your sign-up country.
- `DIAL_ALLOWLIST` **(new)**: outside production the dialer refuses any number not on this list, so test data can't ring a stranger. `phone.py` doesn't need it, because you type the number yourself.
- The dialer never calls 112 and never says that help is on the way.

**Environment variables (names only; values stay in `.env` or Render)**

| Variable | Status |
|---|---|
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | Read by `phone.py` from the root `.env`. Listed in `.env.example`; fill them in |
| `TWILIO_FROM_NUMBER` | Read by `phone.py`: your Twilio number, in `+` format |
| `VOICE_PUBLIC_URL` | Read by `phone.py` when `--url` isn't given: the public `https://` address (ngrok locally) |
| `INTERNAL_API_URL`, `INTERNAL_API_TOKEN` | Already read by `bot.py` |
| `REDIS_URL` | Same Redis as the web app's relay |
| `MAX_CONCURRENT_CALLS`, `DIAL_ALLOWLIST` | New |

**Packages:** `voice-service/requirements.txt` adds `twilio` to the agent and audio requirements. Still to add: `redis`. The `websocket` extra of `pipecat-ai` turned out not to be needed; the `runner` extra already brings FastAPI.

**Deploys:** on shutdown, stop claiming, let live calls finish, then exit. The stack doc notes that Render waits 30 s by default and can be extended to 300 s. Use 300.

---

## 10. Build order

| Step | What | Done when |
|---|---|---|
| **D1. One test call** (built, not yet tried on a real phone) | `phone.py` dials **your own phone** with the dummy contact alert. Inline TwiML, `/ws/twilio`, signature and token checks. ngrok; no Redis, no web app | You answer, hear the alert, interrupt it, and the call hangs up by itself |
| **D2. Call tracking** | Status and voicemail callbacks, dial record in Redis, finaliser | Answered, declined, unanswered and voicemail calls each store the right result |
| **D3. Recovery** | Reconciler, §7.1 lookup, write-back queue | Killing the process at each row of §7.2 loses nothing and never rings twice |
| **D4. Check-ins** | Check-in agent, stream consumer, sweeper, claim, started, outcome | A journey made in the web app calls you on time and the dashboard shows the result |
| **D5. Escalation** | §8, including the web app changes, SMS and contact call | Missing every retry texts and calls the contact, even if the dialer restarts halfway |

Check these on the D1 and D2 calls, because the docs read so far don't settle them:

- the exact URL Twilio signs for the websocket. `phone.py` expects the `wss://` address from the TwiML, which is what [a tester found](https://dev.classmethod.jp/en/articles/twilio-conversationrelay-websocket-signature-verification/) for ConversationRelay, a sister product. If a real call prints "Refused a connection without a valid Twilio signature" with the right token, this is why;
- voicemail detection running alongside `<Connect><Stream>`. Twilio counts both against a limit of four audio forks per call and advises starting streams after detection finishes. We expect to stay under the limit, but it is untested;
- speech recognition quality on 8 kHz phone audio.

---

## 11. Decisions for you

| # | Question | Recommendation |
|---|---|---|
| 1 | Add the `call_attempts` table? | Yes, before D5 |
| 2 | If the contact doesn't answer, how many more tries? `call-context` has only one contact today | Two more, 2 minutes apart, then log it clearly on the dashboard |
| 3 | On an app SOS, call the traveller first or go straight to the contact? (split Q8) | Straight to the contact, as the split doc leans |
| 4 | Pipecat Cloud or our own server? | Our own on Render, as already planned. The dialer needs Redis and the private internal API |

---

## 12. Technical guide: how the code is built

Part A explains the code that exists. Part B is how to build D2 to D5, with code to start from.

### Part A: what `phone.py` does today

#### 12.1 The files

| File | Role in a phone call |
|---|---|
| `voice-service/phone.py` | Command line, web server, dialling, following the call |
| `voice-service/bot.py` | `contactCall()` builds the call from a dummy journey and picks where the result is written. Also the browser version |
| `voice-service/call.py` | `ContactCall`: joins the audio and agent layers into one Pipecat pipeline |
| `voice-service/callcontext.py` | Turns a `call-context` into the audio layer's settings input |
| `voice-service/audio/` | Speech to text, turn taking, silence, voicemail, text to speech, ending the call |
| `voice-service/agent/` | The conversation: a LangGraph graph in the pipeline's LLM slot |
| `voice-service/dummy/` | Journeys in the real `call-context` shape. `asIfNow()` moves their times to the last few minutes |
| `voice-service/tests/test_phone.py` | Tests for the phone part |

`phone.py` knows about Twilio and nothing about the conversation. `ContactCall` knows the conversation, and only learns `transport="twilio"`, which makes everything run at 8 kHz.

#### 12.2 Inside `phone.py`

| Piece | Job | Why it is like this |
|---|---|---|
| `phoneNumber()` | Accepts `+91 98765-43210`, returns `+919876543210` | Without a country code Twilio could ring someone else. It also rejects short numbers such as 112 |
| `publicHost()` | Turns the ngrok address into a host name | Stops `localhost` before dialling |
| `PhoneLine` | The server side of one call: `/health`, `/ws/twilio`, the TwiML and the one-time token | Holds no conversation code. It gets a `converse` function, so tests can pass a fake |
| `tunnelWorks()` | Fetches `/health` through the public address and compares a random id | Proves the address leads to this process. Otherwise someone would answer a dead call |
| `callPhone()` | Places the call, asks Twilio for its status every second, hangs up if we stop early | Its `finally` block makes sure no call is left running |
| `main()` | Starts the server, then checks the tunnel, then dials. Stops the server last | The server must be ready before the phone can be answered |

#### 12.3 From command to conversation

```mermaid
sequenceDiagram
    autonumber
    participant M as phone.py main()
    participant S as Server (PhoneLine)
    participant T as Twilio
    participant C as ContactCall

    M->>S: start uvicorn on localhost:7860
    M->>S: GET https://<public host>/health, through ngrok
    M->>T: calls.create(to, from, inline TwiML)
    T-->>M: call SID
    Note over M,T: from here main() reads the call status every second
    T->>S: open wss://<public host>/ws/twilio
    S->>S: check X-Twilio-Signature, then accept
    T->>S: "connected", then "start" with callSid and token
    S->>S: check the token and cross it out
    S->>C: converse(websocket, callSid)
    C->>T: bot audio
    T->>C: caller audio
    C->>T: conversation over: hang up through Twilio's API
    T-->>M: status "completed"
    M->>S: wait up to 15 s for the result, then stop
```

**The TwiML** tells Twilio what to do once the phone is answered. `PhoneLine.twiml()` produces:

```xml
<Response>
  <Connect>
    <Stream url="wss://your-name.ngrok-free.app/ws/twilio">
      <Parameter name="token" value="..." />
    </Stream>
  </Connect>
</Response>
```

`<Connect><Stream>` is the two-way version: Twilio sends the caller's audio and plays what we send back. The call lasts as long as the websocket. (`<Start><Stream>` only listens, so it can't be used here.)

**The messages on the websocket** are JSON text:

| Direction | Message | Handled by |
|---|---|---|
| Twilio to us | `{"event": "connected", ...}` | `parse_telephony_websocket()` |
| Twilio to us | `{"event": "start", "start": {"streamSid", "callSid", "customParameters": {"token"}}}` | `parse_telephony_websocket()`, which gives `call_id` and `body` |
| Twilio to us | `{"event": "media", "media": {"payload": "<base64 mu-law>"}}`, many per second | `TwilioFrameSerializer` |
| Us to Twilio | `{"event": "media", "streamSid", "media": {"payload"}}` | `TwilioFrameSerializer` |
| Us to Twilio | `{"event": "clear", "streamSid"}` when the caller interrupts | `TwilioFrameSerializer`. Twilio drops the speech it had queued, so the bot goes quiet at once |

**The two checks**

1. **Signature, before accepting.** Twilio signs the address with your Auth Token. We check it against `self.streamUrl`, the same string that went into the TwiML. `websocket.url` would be wrong: behind ngrok it is the local address.
2. **Token, after "start".** The signature proves it is Twilio. The token proves it is *this* call, and works once, so a copied handshake is refused.

#### 12.4 Joining the voice pipeline

```python
call = contactCall(scenario, callSid, log, transport="twilio")          # settings, facts, agent
transport = await create_transport(WebSocketRunnerArguments(websocket), call.audio.transport_params())
await call.run(transport)                                               # returns when the call is over
```

`create_transport` sees that the socket is Twilio's, picks the `"twilio"` entry of `transport_params()`, and builds the serializer with the SID and token from the environment. That is why both must be in `.env` even though we never pass them.

`ContactCall.build()` then makes this pipeline. Audio and text move through it from top to bottom:

| # | Processor | Does |
|---|---|---|
| 1 | `transport.input()` | Decodes Twilio's mu-law into 8 kHz audio |
| 2 | `TurnSafeSTT` | AssemblyAI: audio to text, and decides when the person has finished |
| 3 | `AudioGuard` | Watches every transcript for a voicemail greeting or a wrong person, and the line for dead air |
| 4 | user aggregator | Collects the words of one turn, decides if it interrupts the bot, runs the silence timer |
| 5 | `LangGraphLLMService` | Runs the agent graph once per turn and streams sentences out |
| 6 | AssemblyAI TTS | Text to 8 kHz audio |
| 7 | `transport.output()` | Encodes to mu-law and sends it. On `EndFrame`, hangs up the call |
| 8 | assistant aggregator | Saves what the bot said. It comes after the output, so it saves only words that were really played |

`audio.attach()` connects the start, silence and hang-up events. `brain.attach()` adds the agent's own reactions to call start and silence.

**The first seconds.** The websocket opening counts as "connected". The audio layer speaks the fixed greeting, and `on_call_start` makes the graph ask "Am I speaking with ...?" No model is involved yet, so there is no wait for one.

#### 12.5 How a call ends

| Cause | What happens | Result recorded |
|---|---|---|
| Conversation finished | The agent sends `end`, `audio.end_call()` queues `EndFrame`, the last words play, the serializer hangs up | What the agent decided, such as `committed` |
| The person hangs up | The websocket closes, `cleanup()` runs, the worker is cancelled | `hung_up_before_briefing` or `hung_up_after_briefing`, or `committed` if they had already said what they would do |
| Nobody speaks | One "Are you there?", then the call ends | `no_answer`, or `acknowledged_no_action` after the briefing |
| Voicemail greeting heard | Ends at once, says nothing private | `voicemail` |
| Speech provider dies | An apology if possible, then the call ends | `failed` |
| 5 minutes pass | `max_call_duration_s` ends it. Twilio's `time_limit` is one minute later, as a backstop | As for silence |
| Ctrl-C | `callPhone()` sets the call to `completed` at Twilio | As for a hang-up |
| Busy, declined or not answered | The websocket never opens. `phone.py` prints Twilio's status | None yet: D2 adds this |

The result is worked out once, in `LangGraphLLMService.cleanup()`, whatever the cause. It goes to `onEffect`: the log file by default, or the web app when `INTERNAL_API_URL` is set.

#### 12.6 Two rules to keep when changing this code

- **Never block the event loop.** The server, the audio and the status checks share one thread. Twilio's Python client blocks, so every use goes through `asyncio.to_thread()`. One blocking call is heard as a gap in the bot's voice.
- **Dial last, hang up in `finally`.** Everything that can fail cheaply is checked before `calls.create`. After it, every way out must end the call.

#### 12.7 Testing without a phone

```sh
cd voice-service
uv run --no-project --python 3.12 --with-requirements requirements.txt python -m pytest -q tests/test_phone.py
```

The tests need no keys and place no calls. They cover a good handshake, a replayed one, a wrong token, a wrong signature, an unanswered call, hanging up on stop, and bad numbers and addresses. To pretend to be Twilio, sign the address with `RequestValidator(token).compute_signature(url, {})` and send `connected` and `start`, as `connect()` in that file does.

### Part B: building the rest

The code below is **not in the repo**. It was run on 25 Dec 2026 with a fake Redis, a fake Twilio and a fake web app, never against the real ones. Paste a file when you start its step, and write its tests with it.

#### 12.8 Where things go

```
voice-service/
  phone.py              stays, as the manual test
  server.py             new: starts everything below in one process
  dialer/
    store.py            D2  dial records in Redis
    webhooks.py         D2  Twilio status and voicemail callbacks
    results.py          D2  Twilio status -> our result
    stream.py           D2  /ws/twilio for many calls
    place.py            D2  place a call once
    api.py              D2  client for /internal/v1
    finish.py           D2, D3  finaliser and reconciler
    consumer.py         D4  Redis streams and sweeper
    escalate.py         D5  escalate, text, call the contact
  agent/                D4  a second graph, for the check-in call
```

Add `redis` to `requirements.txt`. For tests, add `fakeredis[lua]`.

```mermaid
flowchart TB
    RS["Redis streams"] --> CO["consumer.py"]
    SW["sweeper: /checkins/due"] --> CO
    CO -- "claim, started" --> API["api.py -> web app"]
    CO --> PL["place.py"]
    PL -- "calls.create" --> TW["Twilio"]
    PL <--> ST["store.py: dial records"]
    TW -- "audio" --> SM["stream.py -> pipeline"]
    TW -- "callbacks" --> WH["webhooks.py"]
    SM -- "agent result" --> ST
    WH -- "status, AnsweredBy" --> ST
    WH -- "call ended" --> FI["finish.py"]
    FI -- "outcome, event" --> API
    FI --> ES["escalate.py"]
    ES -- "SMS" --> TW
    ES --> PL
```

#### 12.9 D2: the dial record (`store.py`)

One Redis hash per dial (§5.2). Checking a value and then writing it must be one step, or two workers can both pass the check. Lua scripts give that.

```python
import hashlib
import time

STATES = ("intent", "dialled", "ringing", "answered", "streaming", "ended", "written")
KEEP_S = 24 * 3600

INTEND = """
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
redis.call('HSET', KEYS[1], unpack(ARGV, 2))
redis.call('ZADD', KEYS[2], ARGV[1], KEYS[1])
return 1"""
ADVANCE = """
if tonumber(ARGV[1]) <= tonumber(redis.call('HGET', KEYS[1], 'rank') or 99) then return 0 end
redis.call('HSET', KEYS[1], 'rank', ARGV[1], unpack(ARGV, 2))
return 1"""
TAKE_TOKEN = """
if redis.call('HGET', KEYS[1], 'token_hash') ~= ARGV[1] then return 0 end
redis.call('HDEL', KEYS[1], 'token_hash')
return 1"""


def hashed(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class DialStore:
    """dial:{dial_id} and dials:open. Lua scripts, because each check and its write must be one step."""

    def __init__(self, redis) -> None:  # redis.asyncio.Redis(decode_responses=True)
        self.redis = redis

    async def intend(self, dialId: str, token: str, **fields: str) -> bool:
        """Save the intent before dialling. False: this dial already exists, so recover it instead (§7.1)."""
        now = time.time()
        record = {"state": "intent", "rank": 0, "intent_at": now, "token_hash": hashed(token), **fields}
        flat = [item for pair in record.items() for item in pair]
        return bool(await self.redis.eval(INTEND, 2, f"dial:{dialId}", "dials:open", now + 15, *flat))

    async def advance(self, dialId: str, state: str, **fields: str) -> bool:
        """Forward only, so late, repeated and out-of-order callbacks change nothing."""
        flat = [item for pair in {"state": state, **fields}.items() for item in pair]
        return bool(await self.redis.eval(ADVANCE, 1, f"dial:{dialId}", STATES.index(state), *flat))

    async def note(self, dialId: str, **fields: str) -> None:
        await self.redis.hset(f"dial:{dialId}", mapping=fields)

    async def takeToken(self, dialId: str, token: str) -> bool:
        return bool(await self.redis.eval(TAKE_TOKEN, 1, f"dial:{dialId}", hashed(token)))

    async def get(self, dialId: str) -> dict[str, str]:
        return await self.redis.hgetall(f"dial:{dialId}")

    async def close(self, dialId: str) -> None:
        await self.advance(dialId, "written")
        await self.redis.zrem("dials:open", f"dial:{dialId}")
        await self.redis.expire(f"dial:{dialId}", KEEP_S)
```

`rank` is the position in `STATES`. Comparing ranks replaces the `SequenceNumber` check of §6: a late "ringing" can't move a finished call back.

#### 12.10 D2: callbacks and results

```python
import asyncio
from collections.abc import Awaitable, Callable
from urllib.parse import parse_qsl

from fastapi import APIRouter, HTTPException, Request, Response
from twilio.request_validator import RequestValidator

from dialer.store import DialStore

STATE_FOR = {"queued": "dialled", "initiated": "dialled", "ringing": "ringing", "in-progress": "answered"}


def webhooks(host: str, authToken: str, store: DialStore, live: dict, finish: Callable[[str], Awaitable[None]]):
    """`live` maps dial_id to the ContactCall running in this process. `finish` is the finaliser."""
    router, validator, tasks = APIRouter(), RequestValidator(authToken), set()

    async def twilioForm(request: Request) -> dict[str, str]:
        form = dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))
        url = f"https://{host}{request.url.path}"  # what Twilio signed, not the address behind the proxy
        if not validator.validate(url, form, request.headers.get("x-twilio-signature", "")):
            raise HTTPException(403)
        return form

    @router.post("/twilio/status/{dialId}", status_code=204)
    async def status(dialId: str, request: Request) -> Response:
        form = await twilioForm(request)
        state = STATE_FOR.get(form["CallStatus"], "ended")
        moved = await store.advance(
            dialId,
            state,
            call_sid=form["CallSid"],
            twilio_status=form["CallStatus"],
            sip_code=form.get("SipResponseCode", ""),
        )
        if moved and state == "ended":  # answer Twilio now, work afterwards
            task = asyncio.create_task(finish(dialId))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        return Response(status_code=204)

    @router.post("/twilio/amd/{dialId}", status_code=204)
    async def amd(dialId: str, request: Request) -> Response:
        form = await twilioForm(request)
        await store.note(dialId, answered_by=form["AnsweredBy"])
        if call := live.get(dialId):
            await call.audio.on_amd_result(form["AnsweredBy"])
        return Response(status_code=204)

    return router
```

- The signature covers the form fields too, so all of them go into `validate()`, including empty ones.
- Voicemail detection can finish **before** the websocket opens. When the stream starts, read `answered_by` from the record and pass it to `on_amd_result()` if it is already there.
- Reading the body with `parse_qsl` avoids adding the `python-multipart` package.

Turning Twilio's words into ours is a pure function of the record, so the table in §6.1 can be tested line by line:

```python
from collections.abc import Mapping

from audio.logic.caller import classify_answered_by


def checkInOutcome(dial: Mapping[str, str]) -> str:
    """The table in §6.1. `dial` is the Redis record once Twilio has sent its final status."""
    if dial.get("agent_result"):
        return dial["agent_result"]  # confirmed_safe, help_requested or uncertain
    if classify_answered_by(dial.get("answered_by")) == "machine":
        return "no_answer"
    status = dial["twilio_status"]
    if status in ("no-answer", "busy"):
        return "no_answer"
    if status == "failed" and dial.get("sip_code") == "404":
        return "unreachable"
    if status == "completed" and dial.get("streamed"):
        return "uncertain"
    return "failed"


def contactResult(dial: Mapping[str, str]) -> str:
    if dial.get("agent_result"):
        return dial["agent_result"]
    if classify_answered_by(dial.get("answered_by")) == "machine":
        return "voicemail"
    return "no_answer" if dial["twilio_status"] in ("no-answer", "busy") else "failed"
```

#### 12.11 D2: placing a call once (`place.py`)

```python
import asyncio
import secrets
from datetime import UTC, datetime

from twilio.base.exceptions import TwilioRestException
from twilio.rest import Client
from twilio.twiml.voice_response import Connect, VoiceResponse

from dialer.store import DialStore


class Dialer:
    def __init__(self, client: Client, store: DialStore, host: str, fromNumber: str) -> None:
        self.client, self.store, self.host, self.fromNumber = client, store, host, fromNumber

    def twiml(self, dialId: str, token: str) -> str:
        connect = Connect()
        stream = connect.stream(url=f"wss://{self.host}/ws/twilio")
        stream.parameter(name="dial_id", value=dialId)
        stream.parameter(name="token", value=token)
        response = VoiceResponse()
        response.append(connect)
        return str(response)

    async def place(self, dialId: str, to: str, timeLimit: int, **fields: str) -> str | None:
        """Ring `to` once, however often this is called with the same dialId. None: not known yet, look again later."""
        token = secrets.token_urlsafe(24)
        if not await self.store.intend(dialId, token, **fields):
            return await self.recover(dialId, to)
        callbacks = f"https://{self.host}/twilio"
        try:
            call = await asyncio.to_thread(
                self.client.calls.create,
                to=to,
                from_=self.fromNumber,
                twiml=self.twiml(dialId, token),
                timeout=30,
                time_limit=timeLimit,
                status_callback=f"{callbacks}/status/{dialId}",
                status_callback_event=["initiated", "ringing", "answered", "completed"],
                machine_detection="Enable",
                async_amd="true",
                async_amd_status_callback=f"{callbacks}/amd/{dialId}",
            )
        except TwilioRestException as error:
            if error.status < 500 and error.status != 429:  # refused: it never rang
                await self.store.advance(dialId, "ended", twilio_status="failed", error=str(error.code))
                raise
            return None
        except OSError:  # no reply: it may be ringing right now
            return None
        await self.store.advance(dialId, "dialled", call_sid=call.sid)
        return call.sid

    async def recover(self, dialId: str, to: str) -> str | None:
        """§7.1: our record, else Twilio's own list."""
        dial = await self.store.get(dialId)
        if dial.get("call_sid"):
            return dial["call_sid"]
        since = datetime.fromtimestamp(float(dial["intent_at"]) - 2, UTC)
        calls = await asyncio.to_thread(self.client.calls.list, to=to, limit=20)
        # date_created, not start_time: a call still in Twilio's queue has no start time.
        for call in calls:
            if call.date_created >= since:
                await self.store.advance(dialId, "dialled", call_sid=call.sid)
                return call.sid
        return None
```

`place()` can be called again with the same `dialId` as often as you like. `None` means "Twilio may or may not have it". Never dial again on `None`; the reconciler decides (§7.1).

When Twilio refuses the call, no callback will come. The caller must catch `TwilioRestException` and run `finish(dialId)` itself.

#### 12.12 D2: the websocket for many calls (`stream.py`)

The same steps as `PhoneLine.stream`, with the token and the journey looked up instead of kept in memory:

```python
from fastapi import WebSocket
from pipecat.runner.types import WebSocketRunnerArguments
from pipecat.runner.utils import create_transport, parse_telephony_websocket
from twilio.request_validator import RequestValidator

from agent.writeback import EventWriter
from audio.pipeline import session_log
from call import ContactCall
from dialer.api import NightShiftApi
from dialer.store import DialStore


class PhoneStream:
    """WS /ws/twilio for many calls: PhoneLine.stream, with the token and the call looked up in Redis."""

    def __init__(self, host: str, authToken: str, store: DialStore, api: NightShiftApi, live: dict, **web: str) -> None:
        self.url, self.validator = f"wss://{host}/ws/twilio", RequestValidator(authToken)
        self.store, self.api, self.live, self.web = store, api, live, web

    async def __call__(self, websocket: WebSocket) -> None:
        if not self.validator.validate(self.url, {}, websocket.headers.get("x-twilio-signature", "")):
            await websocket.close(1008)
            return
        await websocket.accept()
        _, started = await parse_telephony_websocket(websocket)
        body = started.get("body") or {}
        dialId = body.get("dial_id", "")
        if not await self.store.takeToken(dialId, body.get("token", "")):
            await websocket.close(1008)
            return
        callSid = started["call_id"]
        await self.store.advance(dialId, "streaming", streamed="1", call_sid=callSid)
        dial = await self.store.get(dialId)
        context = await self.api.callContext(dial["journey_id"])
        write = EventWriter(self.web["baseUrl"], self.web["token"], callSid, dial["journey_id"])

        async def onEffect(effect: dict) -> None:
            if effect["kind"] == "contact_called":  # for the finaliser, before the network call that may fail
                await self.store.note(dialId, agent_result=effect["data"]["result"])
            await write(effect)

        with session_log(self.web["logs"], prefix="phone") as log:
            escalation = {"reason": dial["reason"]}
            call = ContactCall(
                context, callId=callSid, escalation=escalation, transport="twilio", onEffect=onEffect, log=log
            )
            transport = await create_transport(WebSocketRunnerArguments(websocket), call.audio.transport_params())
            self.live[dialId] = call
            try:
                await call.run(transport)
            finally:
                self.live.pop(dialId, None)
```

`server.py` creates the FastAPI app and one shared `live` dictionary. It adds `webhooks(...)`, registers `PhoneStream` at `/ws/twilio`, and starts the loops of 12.14 and 12.15 in the app's lifespan.

#### 12.13 D2 and D4: the web app client (`api.py`)

```python
import asyncio
import uuid
from typing import Any

import httpx


class Taken(Exception):
    """409: someone else has it, or the state moved on."""


class NightShiftApi:
    """The /internal/v1 calls the dialer makes. Every POST carries a key, so sending it again is harmless."""

    def __init__(self, baseUrl: str, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        headers = {"Authorization": f"Bearer {token}"}
        self.http = httpx.AsyncClient(base_url=baseUrl.rstrip("/"), headers=headers, timeout=5, transport=transport)

    async def send(self, method: str, path: str, *, key: str | None = None, tries: int = 4, **kwargs: Any) -> Any:
        headers = {"Idempotency-Key": key} if key else {}
        for attempt in range(tries):
            if attempt:
                await asyncio.sleep(0.5 * 2**attempt)
            try:
                response = await self.http.request(method, path, headers=headers, **kwargs)
            except httpx.TransportError:
                continue
            if response.status_code == 409:
                raise Taken(response.json().get("detail", ""))
            if response.status_code < 500 and response.status_code != 429:
                response.raise_for_status()
                return response.json() if response.content else None
        raise RuntimeError(f"{method} {path} failed {tries} times")  # put it in voice:writeback

    async def due(self, before: str) -> list[dict]:
        return await self.send("GET", "/checkins/due", params={"before": before})

    async def callContext(self, journeyId: str) -> dict:
        return await self.send("GET", f"/journeys/{journeyId}/call-context")

    async def claim(self, checkInId: str, workerId: str) -> dict:
        body = {"worker_id": workerId, "lease_sec": 60}
        return await self.send("POST", f"/checkins/{checkInId}/claim", key=str(uuid.uuid4()), json=body)

    async def started(self, checkInId: str, callSid: str) -> None:
        await self.send("POST", f"/checkins/{checkInId}/started", key=f"{callSid}:started", json={"call_sid": callSid})

    async def outcome(self, checkInId: str, key: str, **body: Any) -> None:
        await self.send("POST", f"/checkins/{checkInId}/outcome", key=f"{key}:outcome", json=body)

    async def escalate(self, journeyId: str, reason: str) -> None:
        await self.send("POST", f"/journeys/{journeyId}/escalate", json={"reason": reason})

    async def event(self, journeyId: str, key: str, kind: str, summary: str, **data: Any) -> None:
        body = {"kind": kind, "provenance": "system_generated", "summary": summary, "data": data}
        await self.send("POST", f"/journeys/{journeyId}/events", key=f"{key}:{kind}", json=body)
```

A `409` is an answer, not an error to retry, so it gets its own exception. For the keys, see §7.3.

#### 12.14 D2 and D3: finaliser and reconciler (`finish.py`)

```python
import asyncio
import time
from datetime import UTC, datetime

import httpx

from dialer.api import NightShiftApi, Taken
from dialer.escalate import Escalation
from dialer.place import Dialer
from dialer.results import checkInOutcome, contactResult
from dialer.store import DialStore

ENDED = ("completed", "busy", "failed", "no-answer", "canceled")
AGENT_WAIT_S = 20
MISSED = ("no_answer", "unreachable", "failed", "uncertain")


class Finaliser:
    """The only code that reports how a dial ended (§6.1). Safe to run twice for the same dial."""

    def __init__(self, store: DialStore, api: NightShiftApi, dialer: Dialer, escalation: Escalation) -> None:
        self.store, self.api, self.dialer, self.escalation = store, api, dialer, escalation

    async def finish(self, dialId: str) -> None:
        dial = await self.store.get(dialId)
        waitUntil = time.monotonic() + AGENT_WAIT_S
        while dial.get("streamed") and not dial.get("agent_result") and time.monotonic() < waitUntil:
            await asyncio.sleep(1)
            dial = await self.store.get(dialId)
        if dial["purpose"] == "checkin":
            await self.checkIn(dialId, dial)
        else:
            await self.contact(dialId, dial)
        await self.store.close(dialId)

    async def checkIn(self, dialId: str, dial: dict[str, str]) -> None:
        outcome, attempt, journeyId = checkInOutcome(dial), int(dial["attempt"]), dial["journey_id"]
        policy = (await self.api.callContext(journeyId))["retry_policy"]
        reason = None
        if outcome == "help_requested":
            reason = "sos"
        elif outcome in MISSED and attempt >= policy["retry_attempts"]:
            reason = "missed_checkins"
        if reason:  # before the outcome: a crash after the outcome alone would tell nobody (§8)
            await self.escalation.decide(journeyId, reason)
        detail = {k: dial[k] for k in ("twilio_status", "answered_by", "sip_code") if dial.get(k)}
        try:
            await self.api.outcome(
                dial["check_in_id"],
                dial.get("call_sid") or dialId,
                status=outcome,
                attempt=attempt,
                call_sid=dial.get("call_sid"),
                detail=detail,
                # From the record, not the clock: a repeat must send the same body or its key gives 422.
                occurred_at=datetime.fromtimestamp(float(dial["intent_at"]), UTC).isoformat(),
            )
        except Taken:
            pass  # superseded, or an outcome is already stored for this attempt
        if reason:
            await self.escalation.notify(journeyId)

    async def contact(self, dialId: str, dial: dict[str, str]) -> None:
        result = contactResult(dial)
        summary = f"Alert call to the contact: {result.replace('_', ' ')}."
        try:
            await self.api.event(
                dial["journey_id"], dial.get("call_sid") or dialId, "contact_called", summary, result=result
            )
        except httpx.HTTPStatusError as error:
            if error.response.status_code != 422:  # 422: the agent's own version is already stored under this key
                raise

    async def reconcile(self) -> None:
        """Every 15 s: finish what a crashed worker or a lost callback left open (§7.2)."""
        now = time.time()
        for key in await self.store.redis.zrangebyscore("dials:open", 0, now):
            dialId = key.removeprefix("dial:")
            dial = await self.store.get(dialId)
            await self.store.redis.zadd("dials:open", {key: now + 30})
            if dial["state"] != "ended":
                if not dial.get("call_sid"):
                    context = await self.api.callContext(dial["journey_id"])
                    person = "traveller" if dial["purpose"] == "checkin" else "escalation_contact"
                    if not await self.dialer.recover(dialId, context[person]["phone_e164"]):
                        # Twilio has no such call. Forget the dial: the sweeper or the escalation places it again.
                        await self.store.redis.delete(key)
                        await self.store.redis.zrem("dials:open", key)
                    continue
                call = await asyncio.to_thread(self.dialer.client.calls(dial["call_sid"]).fetch)
                if call.status not in ENDED:
                    continue
                await self.store.advance(dialId, "ended", twilio_status=call.status)
            await self.finish(dialId)
```

- **Order in `checkIn()`:** decide the escalation, record the outcome, then tell the contact. §8 explains why.
- **`reconcile()`** calls the same `finish()` as the callback. There is one way to close a dial, reached from two places.
- When a lost dial is deleted, the check-in's lease has usually run out as well. The sweeper then claims it again with the same attempt number and dials.
- Not covered yet: posting `started` for a check-in call found by `recover()`, and the `voice:writeback` queue. Both are in the §7.2 table.

#### 12.15 D4: due check-ins (`consumer.py`)

```python
import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from redis.exceptions import ResponseError

from dialer.api import NightShiftApi, Taken
from dialer.place import Dialer

log = logging.getLogger(__name__)
GROUP = "voice-workers"
STREAMS = ("voice:sos", "voice:checkins")  # SOS first: Redis answers in this order
SEEN_S = 24 * 3600


class Consumer:
    def __init__(self, redis, workerId: str, handle: Callable[[dict[str, str]], Awaitable[None]]) -> None:
        self.redis, self.workerId, self.handle = redis, workerId, handle

    async def prepare(self) -> None:
        for stream in STREAMS:
            try:
                await self.redis.xgroup_create(stream, GROUP, id="0", mkstream=True)
            except ResponseError as error:
                if "BUSYGROUP" not in str(error):  # already there
                    raise

    async def once(self, block: int | None = 2000) -> None:
        for stream in STREAMS:  # what a crashed worker read but never finished
            _, entries, *_ = await self.redis.xautoclaim(stream, GROUP, self.workerId, min_idle_time=60_000, count=10)
            await self.process(stream, entries)
        wanted = dict.fromkeys(STREAMS, ">")
        for stream, entries in await self.redis.xreadgroup(GROUP, self.workerId, wanted, count=10, block=block):
            await self.process(stream, entries)

    async def process(self, stream: str, entries: list) -> None:
        for entryId, event in entries:
            seen = f"seen:{event['event_id']}"
            if not await self.redis.exists(seen):
                try:
                    await self.handle(event)
                except Exception:  # not acked, so XAUTOCLAIM brings it back
                    log.exception("event %s failed", event["event_id"])
                    continue
                await self.redis.set(seen, 1, ex=SEEN_S)  # after the work, never before (§5.2)
            await self.redis.xack(stream, GROUP, entryId)


async def callCheckIn(api: NightShiftApi, dialer: Dialer, checkInId: str, journeyId: str, workerId: str) -> None:
    """The path for both a checkin.due event and a row the sweeper found."""
    try:
        claimed = await api.claim(checkInId, workerId)
    except Taken:
        return
    context = await api.callContext(journeyId)
    status = next(c["status"] for c in context["checkins"] if c["id"] == checkInId)
    if context["status"] != "active" or status != "claimed":
        return
    attempt = claimed["attempt"]  # from the claim, not from the event: the server decides it
    dialId = f"ci:{checkInId}:{attempt}"
    to = context["traveller"]["phone_e164"]
    if not to:
        now = datetime.now(UTC).isoformat()
        await api.outcome(checkInId, dialId, status="unreachable", attempt=attempt, occurred_at=now)
        return
    fields = {"purpose": "checkin", "journey_id": journeyId, "check_in_id": checkInId, "attempt": str(attempt)}
    callSid = await dialer.place(dialId, to, 360, **fields)
    if callSid:  # None: the reconciler finds the call and posts this
        await api.started(checkInId, callSid)


async def sweep(api: NightShiftApi, dialer: Dialer, workerId: str) -> None:
    """Every 30 to 60 s: what the stream missed, such as a claim whose worker died."""
    for row in await api.due(datetime.now(UTC).isoformat()):
        await callCheckIn(api, dialer, row["id"], row["journey_id"], workerId)


async def forever(step: Callable[[], Awaitable[None]], pause: float) -> None:
    while True:
        try:
            await step()
        except Exception:
            log.exception("%s failed", step)
            await asyncio.sleep(1)
        await asyncio.sleep(pause)
```

`handle` receives the event as a dictionary and chooses by `type`:

| `type` | Do |
|---|---|
| `checkin.due` | `callCheckIn(...)` |
| `sos.requested` | `escalation.decide(journeyId, "sos")`, then `notify(journeyId)` (decision 3 in §11) |
| `journey.updated`, `journey.cancelled`, `checkins.rescheduled` | If a call is live for that journey, `call.journeyChanged(freshContext)`. Otherwise nothing: `callCheckIn` reads fresh data anyway |

Run three loops with `forever()`: `consumer.once` with no pause, `sweep` every 30 s, and `reconcile` with `escalation.resume` every 15 s. Before dialling, also take a `slot:calls` place and the journey lock (§5.2); this code doesn't yet.

#### 12.16 D4: the check-in agent

This is the largest missing piece. The audio side is ready: the `checkin` preset has its own greeting, silence timing and emergency words. The conversation has to be built.

**The conversation:** the greeting already asks "Are you okay?" The agent then has to reach one of three results.

| Result | When |
|---|---|
| `confirmed_safe` | They clearly say they are fine. Not "hmm", not silence |
| `help_requested` | They ask for help, say the safe word, or an emergency phrase is heard and not taken back |
| `uncertain` | Anything unclear, someone else answers, or the call drops midway |

**Changes, in order:**

1. **`agent/service.py`:** `LangGraphLLMService` always builds the contact alert graph. Add a `graph` parameter, and move the uses of `Scripts` and `facts.resolution` behind it, so both agents share the streaming, interruption and cleanup code.
2. **`agent/checkin/`:** its own state, scripts, prompts and graph. Start with two nodes, `ask` and `closing`. Reuse `Turn`, `SafetyFilter` and the tool style from `agent/agents/`.
3. **Emergency words:** `audio.hooks.on_emergency` already fires before the turn ends, but the agent doesn't listen to it. In `attach()`, queue an `AgentEventFrame({"kind": "emergency"})`, as is done for silence.
4. **The model must not decide safety alone.** Follow `identity.py`: a plain function judges the words, the model judges the meaning, and `confirmed_safe` needs both. If they disagree, ask again, then record `uncertain`.
5. **`call.py`:** a `CheckInCall` next to `ContactCall`, with `purpose="checkin"`. Both can share `build()`.
6. **`stream.py`:** choose the class by `dial["purpose"]`. For check-ins, save the result with `store.note(dialId, agent_result=...)` only: the finaliser posts it.
7. **`agent/evals.py`:** add check-in replies, above all unclear ones: "yeah, I guess", "who is this?", "I'm fine" in a frightened context, a stranger answering.

Changing the journey during the call ("I'll be 20 minutes late") goes through `POST /journeys/{id}/changes`. Leave it for a second version.

#### 12.17 D5: escalation (`escalate.py`)

```python
import asyncio
import time
from datetime import UTC, datetime

from agent.facts import buildIncidentFacts
from agent.scripts import Scripts
from dialer.api import NightShiftApi, Taken
from dialer.place import Dialer

OPEN = ("scheduled", "active", "escalated")


def smsText(context: dict, reason: str) -> str:
    """The same facts the call uses, so the text and the bot can't disagree."""
    lines = Scripts(buildIncidentFacts(context, reason=reason), datetime.now(UTC))
    return " ".join(
        [
            f"NightShift safety alert about {lines.name}.",
            lines.happened(),
            lines.journey(),
            lines.lastSafe(),
            "NightShift has not contacted the police.",
        ]
    )


class Escalation:
    """esc:{journey_id}: each finished step is saved, so running notify() again resumes instead of repeating."""

    def __init__(self, redis, api: NightShiftApi, dialer: Dialer) -> None:
        self.redis, self.api, self.dialer = redis, api, dialer

    async def decide(self, journeyId: str, reason: str) -> None:
        """Steps 1 to 3 of §8. From here on the escalation is owed, whatever crashes."""
        if await self.redis.hget(f"esc:{journeyId}", "step") == "done":
            return
        await self.redis.hsetnx(f"esc:{journeyId}", "reason", reason)
        await self.redis.zadd("escs:open", {f"esc:{journeyId}": time.time() + 30})
        context = await self.api.callContext(journeyId)
        if await self.skipped(journeyId, context):
            return
        try:
            await self.api.escalate(journeyId, reason)
        except Taken:
            pass  # already escalated for another reason, or still `scheduled`: the contact is told either way

    async def skipped(self, journeyId: str, context: dict) -> bool:
        consent = context["escalation_contact"]["consent_status"]
        if context["status"] in OPEN and consent in (None, "accepted"):
            return False
        why = context["status"] if context["status"] not in OPEN else f"consent {consent}"
        await self.api.event(journeyId, f"esc:{journeyId}", "escalation_skipped", f"Contact not alerted: {why}.")
        await self.close(journeyId)
        return True

    async def notify(self, journeyId: str) -> None:
        """Steps 5 to 7: the text, then the call."""
        key = f"esc:{journeyId}"
        done = await self.redis.hgetall(key)
        if done.get("step") == "done":
            return
        context = await self.api.callContext(journeyId)
        if await self.skipped(journeyId, context):
            return
        contact, reason = context["escalation_contact"], done["reason"]
        sid = done.get("sms_sid")
        if not sid:  # a crash right here sends a second text, which beats sending none
            message = await asyncio.to_thread(
                self.dialer.client.messages.create,
                to=contact["phone_e164"],
                from_=self.dialer.fromNumber,
                body=smsText(context, reason),
            )
            sid = message.sid
            await self.redis.hset(key, mapping={"sms_sid": sid, "sms_at": datetime.now(UTC).isoformat()})
        await self.api.event(journeyId, sid, "contact_sms_sent", f"SMS sent to {contact['name']}.", provider_id=sid)
        dialId = f"ca:{journeyId}:{contact['id']}:0"
        fields = {"purpose": "contact_alert", "journey_id": journeyId, "contact_id": contact["id"], "reason": reason}
        if await self.dialer.place(dialId, contact["phone_e164"], 360, **fields):
            await self.close(journeyId)  # None: not known yet, so it stays open and notify() runs again

    async def close(self, journeyId: str) -> None:
        await self.redis.hset(f"esc:{journeyId}", "step", "done")
        await self.redis.zrem("escs:open", f"esc:{journeyId}")
        await self.redis.expire(f"esc:{journeyId}", 24 * 3600)

    async def resume(self) -> None:
        """Every 15 s, next to Finaliser.reconcile()."""
        for key in await self.redis.zrangebyscore("escs:open", 0, time.time()):
            journeyId = key.removeprefix("esc:")
            await self.decide(journeyId, await self.redis.hget(key, "reason"))  # may itself have been cut short
            await self.notify(journeyId)
```

- `decide()` and `notify()` are separate so the check-in outcome can be posted between them.
- It always texts and then calls. `call-context` has no `escalation_preference` yet, so `sms_only` can't be respected until the web app adds it (§8).
- It calls the contact once. More tries (decision 2 in §11) need the last number of the `dial_id` to go up, after a result that isn't `committed`.
- The record lasts 24 hours after it is done, so a second SOS on the same journey in that time alerts nobody. Decide what a repeat SOS should do before real use.
- The bot says "I've sent you a text" only when told so. Save `sms_at` and pass it to `ContactCall` as `escalation={"smsSentAt": ...}`.

#### 12.18 Tests to write with each step

| Step | Must be proven |
|---|---|
| D2 | Every row of §6.1. Callbacks repeated, late and in the wrong order change nothing. A bad signature gives 403 |
| D3 | For every row of §7.2: stop at that point, run the reconciler, and count the calls. There must be exactly one |
| D4 | Two workers with the same event place one call. A crash before the acknowledgement brings the event back. A cancelled journey isn't called |
| D5 | The escalation is saved before the outcome. Running it again sends no second text. No consent or a finished journey means no text and no call |

Then do each step's "Done when" from §10 on your own phone.

---

## Sources

- Pipecat: [outbound example](https://github.com/pipecat-ai/pipecat-examples/tree/main/twilio-chatbot/outbound), [Twilio websocket guide](https://docs.pipecat.ai/pipecat/telephony/twilio-websockets)
- Twilio: [Call resource](https://www.twilio.com/docs/voice/api/call-resource), [`<Stream>`](https://www.twilio.com/docs/voice/twiml/stream), [Media Streams](https://www.twilio.com/docs/voice/media-streams), [answering machine detection](https://www.twilio.com/docs/voice/answering-machine-detection), [webhook security](https://www.twilio.com/docs/usage/webhooks/webhooks-security), [India voice guidelines](https://www.twilio.com/en-us/guidelines/in/voice), [trial accounts](https://www.twilio.com/docs/usage/tutorials/how-to-use-your-free-trial-account), [error 21215](https://www.twilio.com/docs/api/errors/21215)
- Webhook timeout: [Hookdeck's Twilio guide](https://hookdeck.com/webhooks/twilio/guide-duplicates-ordering-retries-timeouts)
- Render: [Key Value persistence](https://render.com/docs/key-value)
