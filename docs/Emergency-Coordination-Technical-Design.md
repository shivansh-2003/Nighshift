# Emergency Coordination: technical design

**Scope:** consent and verification, SMS, and location sharing.
**Companion to:** `Emergency-Coordination-Features.md`, which describes what people see.
**Based on:** the code at commit `631103a` (27 December 2026).
**Status:** the `web-service` parts (sections 3 to 7) and the web pages (section 8) are built and tested with a fake Twilio; no real text has been sent. **Not built:** the voice service changes (6.5).
**Rule for this design:** the web service owns SMS, confirmation and location. The voice service only makes phone calls.

---

## 1. What exists and what is missing

| Area | In the code today | Missing |
|---|---|---|
| Consent | `emergency_contacts.consent_status` with six values, `consent_updated_at`, one gate `is_escalation_eligible` | Invitations, codes, public pages. The gate lets `NULL` through |
| SMS | Alert text in `voice-service/dialer/escalate.py` (`smsText`) and `place.py` (`Dialer.text`) | No SMS code in the web service, no delivery results |
| Location | `journeys.share_location`, `journeys.last_location`, `users.location_sharing_default` | Nothing collects or sends a location |
| Traveller phone | `users.phone_verified_at` | Nothing sets it |
| "Text only" | `users.escalation_preference` is saved | Not in `call-context`, so the contact is still called |

Pieces to reuse: the event log (`events.record`), the worker's 30-second tick, the advisory-lock loop pattern in `relay.py`, `RateLimit`, and `retention.purge`.

---

## 2. Overview

```mermaid
flowchart LR
    T["Traveller browser"] -->|REST| API["Web service"]
    C["Contact browser"] -->|"public /invite and /alert"| API
    API --> DB[("Postgres")]
    DB --> S["SMS sender loop"]
    S -->|Messages API| TW["Twilio"]
    TW -->|delivery status| API
    V["Voice service"] -->|"escalate, call-context"| API
    V -->|phone calls| TW
```

Three ideas carry the design:

1. **Texts are queued in the database**, in the same transaction as the change that causes them. A crash can't lose one.
2. **Links and codes are derived, not stored.** Each is an HMAC of a row id with a server secret, so the database holds nothing that opens a page.
3. **The web service filters what the voice service sees.** Permissions are applied once, in `call-context`.

---

## 3. Data model (migration `0005`)

### 3.1 Changes to existing tables

| Table | Column | Purpose |
|---|---|---|
| `emergency_contacts` | `traveller_permissions` jsonb | What the traveller offers: `calls`, `journey`, `location` |
| `emergency_contacts` | `contact_permissions` jsonb | What the contact agreed to receive |

A permission applies only when both are true. Location also needs `journeys.share_location`. Text alerts are not a permission: without them the person isn't a contact.

The "assistant" permission in the feature document needs no column yet. The assistant on the alert call can only repeat what `call-context` gives it. Add the column when contacts can phone NightShift.

### 3.2 New tables

**`contact_invitations`**

| Column | Notes |
|---|---|
| `id`, `contact_id` | |
| `user_id`, `phone_e164` | Copied, so limits survive removing and re-adding a contact |
| `status` | `open`, `accepted`, `declined`, `unknown_person`, `superseded`, `expired` |
| `terms_version` | What the contact agreed to |
| `expires_at`, `reminded_at`, `responded_at` | 7 days, one reminder |

**`sms_codes`**: `id`, `purpose` (`traveller_phone`, `contact_accept`), `subject_id`, `phone_e164`, `expires_at` (10 minutes), `attempts` (at most 5), `used_at`.

**`alerts`**: `id`, `journey_id`, `contact_id`, `kind` (`missed_checkins`, `help`), `opened_at`, `closed_at`. This is what the contact's page and the closing text hang on.

**`sms_messages`**

| Column | Notes |
|---|---|
| `id`, `kind`, `to_e164` | `kind` is one of the eight texts in the feature document, or the traveller's verification code |
| `user_id`, `contact_id`, `journey_id`, `alert_id`, `invitation_id`, `code_id` | Whichever apply |
| `dedupe_key` | **Unique.** Example: `alert:{alert_id}` |
| `status` | `queued`, `sending`, `sent`, `delivered`, `failed`, `cancelled` |
| `attempts`, `next_attempt_at`, `provider_sid`, `error_code`, `sent_at` | |

There is **no message body column**. The sender builds the text when it sends it, so locations and links aren't kept in this table.

---

## 4. Code layout

| File | Job |
|---|---|
| `app/domain/consent.py` | Invite, remind, view, code, accept, decline, withdraw, expire |
| `app/domain/alerts.py` | Open and close alerts, queue texts, effective permissions |
| `app/domain/sms.py` | Queue a message, render each `kind`, apply delivery results |
| `app/domain/location.py` | Save, clear, label, age |
| `app/core/links.py` | Make and check signed tokens and codes (standard library `hmac`) |
| `app/core/twilio.py` | Send through the Messages API with `httpx`, check webhook signatures |
| `app/sender.py` | Loop every second, started in `main.py`'s lifespan like the relay |
| `app/api/public.py`, `app/api/webhooks.py` | No sign-in: invitation, alert page, delivery status |

`httpx` must be listed in `pyproject.toml` and `requirements.txt` as a runtime dependency. The Twilio library isn't needed for one request.

### 4.1 The sender

1. Take an advisory lock, as `relay.py` does.
2. Pick due `queued` rows, alerts first, with `FOR UPDATE SKIP LOCKED`. Mark them `sending` and commit.
3. Check again that the message should still go (contact still accepted, not removed). If not, mark it `cancelled`.
4. Render and send, outside any transaction.
5. On success save `provider_sid` and mark `sent`. On a temporary error retry after 1, 2, 4, 8 and 16 seconds. On a refusal mark `failed`.
6. Reset rows stuck in `sending` for over 60 seconds. This can send a text twice, which for an alert is better than not at all. The voice service follows the same rule today.

The worker's 30-second tick is too slow for an SOS, which is why this is its own loop. It doesn't need Redis.

For alert, failed and closing texts on a journey, record a timeline event: `contact_sms_sent`, `contact_sms_delivered` or `contact_sms_failed`.

---

## 5. Consent and verification

### 5.1 Flow

```mermaid
sequenceDiagram
    participant T as Traveller
    participant W as Web service
    participant C as Contact
    T->>W: POST /contacts/{id}/invite
    W-->>C: SMS with link
    C->>W: open /invite#token (read only)
    C->>W: tap Accept, request code
    W-->>C: SMS with 6-digit code
    C->>W: accept with code and permissions
    W-->>C: SMS confirmation
    T->>W: contacts list shows Accepted
```

The code step is included as the feature document describes it. To drop it, remove the code endpoint and the `code` field on accept. Nothing else changes.

### 5.2 Endpoints

Signed-in traveller:

| Endpoint | Does |
|---|---|
| `POST /api/v1/me/phone/code`, `POST /api/v1/me/phone/verify` | Verify the traveller's own number |
| `POST /api/v1/contacts/{id}/invite` | Send or re-send an invitation |
| `POST /api/v1/contacts/{id}/remind` | Once per invitation |
| `PATCH /api/v1/contacts/{id}` | Also takes `traveller_permissions` |
| `GET /api/v1/contacts/{id}/messages` | Kind, status and time of each text |

Public. The token travels in the request body, never in the address, so it stays out of server logs. The page reads it from the part of the link after `#`.

| Endpoint | Does |
|---|---|
| `POST /api/v1/invites/view` | Who invited, last four digits, terms, current state. Changes nothing |
| `POST /api/v1/invites/code` | Text a code to the invited number |
| `POST /api/v1/invites/accept` | Needs the code and the chosen permissions |
| `POST /api/v1/invites/decline` | Optional `unknown_person` |
| `POST /api/v1/invites/withdraw` | For an accepted contact, using the same link |

Declining and withdrawing need no code, because stopping should be easy.

### 5.3 State changes

| From | Event | To |
|---|---|---|
| `NULL` (not invited), `declined`, `expired`, `revoked`, `suspended` | invite | `pending` |
| `pending` | correct code and accept | `accepted` |
| `pending` | decline | `declined` |
| `pending` | worker tick finds it past `expires_at` | `expired` |
| `accepted` | contact withdraws | `revoked` |
| `accepted`, `pending` | phone number edited | `suspended`, and old links stop working |

Lock the contact row for every change. Accepting twice returns the same success.

### 5.4 The gate

`is_escalation_eligible` changes to `consent_status == accepted`. This covers drafts, confirming, mid-journey changes and contact reassignment. Two places need the same change separately:

- `alerts.py`, before queuing a text.
- `voice-service/dialer/escalate.py`, in `pointless`, which also accepts `NULL` today.

A setting, `CONSENT_REQUIRED`, keeps the old behaviour until the pages work. Journeys already open when it is turned on will have no alertable contact, so turn it on when none are open.

### 5.5 When a contact withdraws mid-journey

In one transaction: set `revoked`, `touch` each open journey that uses the contact (so the voice service re-reads it), record `contact_consent_changed`, and queue the "contact unavailable" text to the traveller. Check-in calls continue.

### 5.6 Abuse limits

Without limits, anyone with an account could make NightShift text any number.

| Limit | Value |
|---|---|
| Invitations need a verified traveller phone | Always |
| Invitations per traveller | 5 a day |
| Invitations to one number, from anyone | 3 a day |
| Codes per number | 3 an hour |
| After two declines, or one "I don't know this person" | No more invitations from that traveller to that number |

Count daily limits from `contact_invitations`. `RateLimit` can't do it, because its records are purged after an hour. Also allow only Indian numbers, or a configured list of countries, to limit SMS fraud costs.

---

## 6. SMS alerts

### 6.1 When an alert opens

`alerts.open(db, journey, kind)` is called from two places in `app/domain/journeys.py`:

| Caller | Covers |
|---|---|
| `request_sos` | SOS button and browser voice. The text no longer depends on Redis or the voice service |
| `escalate` | Missed check-ins, and help asked for on a check-in call, which arrives here as `sos` |

`open` does nothing if the same kind of alert was opened for the journey in the last 10 minutes, so a double press sends one text. A help alert after a missed check-in alert is new, and sends again. If the contact isn't accepted, it records `escalation_skipped`.

```mermaid
sequenceDiagram
    participant V as Voice service
    participant W as Web service
    participant C as Contact
    V->>W: POST /escalate
    W->>W: alert + queued SMS, one transaction
    W-->>C: SMS with facts and alert link
    V->>W: GET call-context
    W-->>V: facts, permissions, preference
    V->>C: phone call, unless text only
    V->>W: call-context again when answered
    W-->>V: includes sms_sent_at
```

The call never waits for the text. The bot says "I've sent you a text" only if `sms_sent_at` is set when the contact answers.

### 6.2 Closing text

`end_journey` closes any open alerts and queues one closing text per contact alerted. The wording differs: "told us they are safe" for completed, "ended the journey" for cancelled.

### 6.3 Delivery results

`POST /api/v1/webhooks/twilio/sms` is set as the status callback on each message. Check `X-Twilio-Signature` against the public address of the API, reject if wrong, and never move a status backwards.

### 6.4 Wording

Render alert texts from the same data as `call-context`, so the text and call agree. Move the sentences from `voice-service/agent/scripts.py` that `smsText` uses into `sms.py`. Keep texts short: each 153 characters is one billed segment, and a name in Hindi script drops that to 67.

### 6.5 Changes in the voice service

| File | Change |
|---|---|
| `dialer/escalate.py` | Remove `smsText`, the send and both SMS events. Require `accepted`. Skip the call when `call-context` says text only or calls off |
| `dialer/place.py` | Remove `Dialer.text` |
| `dialer/stream.py` | Take `smsSentAt` from `call-context`, not from the dial record |
| Tests and docs | Update the campaign tests and `docs/INTERNAL_API.md` |

`call-context` gains:

```json
{
  "escalation_preference": "sms_then_call",
  "escalation_contact": {"consent_status": "accepted", "permissions": {"calls": true}},
  "alert": {"sms_status": "sent", "sms_sent_at": "2026-12-27T17:06:00Z"},
  "share_location": true,
  "last_location": {"label": "MG Road", "recorded_at": "2026-12-27T16:54:00Z"}
}
```

`share_location` and `last_location` are the names `agent/facts.py` already reads. When the contact has no journey permission, send origin, destination and arrival as `null`.

Release both services together. If only one is updated, the contact gets two texts or none.

---

## 7. Location sharing

### 7.1 Collect

On the journey page, `navigator.geolocation.watchPosition` runs while the journey is `active` or `escalated` and sharing is on. Send at most every 30 seconds.

| Endpoint | Does |
|---|---|
| `PUT /api/v1/journeys/{id}/location` | `lat`, `lng`, `accuracy_m`, `captured_at` |
| `DELETE /api/v1/journeys/{id}/location` | Turn sharing off and erase the position |

Saving a position **does not call `touch`**. Bumping the version every 30 seconds would invalidate the traveller's edits and flood the voice service. Ignore positions older than the saved one, and positions for journeys that aren't open. Store only the latest, in `journeys.last_location`.

### 7.2 Name the place

A call needs a place name, because `agent/facts.py` ignores coordinates without a `label`. Look it up only when an alert needs it, once per position, and save it with the position. This needs a geocoding provider: Google's Geocoding API is the straightforward choice. If it fails, the text carries only the link, and the call says it has no location.

### 7.3 Show

The alert link opens `/alert#token`, served by `POST /api/v1/alerts/view`. It returns only what the permissions allow: last position and its age, accuracy, destination, expected arrival and last safe check-in. The map is an "Open in Maps" button, so no map library is needed. The page refreshes every 30 seconds.

The link stops working when the journey ends, when the contact withdraws or is removed, or after 24 hours.

### 7.4 Delete

Add to `retention.purge`: clear `last_location` 24 hours after a journey ends, and any position older than 48 hours, which covers escalated journeys nobody closes.

---

## 8. Web app changes

Built as below, with the public pages in `app/(public)/`. "Notify me by" and the profile's "Location sharing" are gone: nothing read either. `eligible` was added to the contact data, because only the server knows whether an uninvited contact may still be alerted.

| Where | Change |
|---|---|
| `app/(public)/invite/page.tsx`, `app/(public)/alert/page.tsx` | New public pages |
| `proxy.ts` | Add `/invite` and `/alert` to the public pages, or contacts are sent to sign-in |
| `app/(app)/contacts` | Status, invite, remind, permissions, message history |
| `app/(app)/settings` | Verify phone. Fix or remove "Notify me by", which nothing reads |
| `app/(app)/journeys/[id]` | Location label, turn-off button, "keep this page open" |
| `components/JourneyForm.tsx` | Only accepted contacts selectable |
| `lib/api-types.ts` | Regenerate |

The public pages need `Referrer-Policy: no-referrer` and no analytics scripts.

`SOS_MESSAGE` and the voice tool reply are already updated in `web-service`. Say a text is being sent only when one was queued.

---

## 9. Settings

| Setting | Use | Service |
|---|---|---|
| `TWILIO_ACCOUNT_SID`, `TWILIO_FROM_NUMBER` | Send | `nightshift-api` |
| `TWILIO_API_KEY`, `TWILIO_API_SECRET` | Sign in to send, as [Twilio's quickstart](https://www.twilio.com/docs/messaging/quickstart) recommends. Without them the auth token is used | `nightshift-api` |
| `TWILIO_AUTH_TOKEN` | Check webhooks. Twilio signs them with this, never with an API key | `nightshift-api` |
| `SMS_ALLOWLIST` | Numbers that may be texted while testing | `nightshift-api` |
| `PUBLIC_WEB_BASE`, `PUBLIC_API_BASE` | Links and status callback | `nightshift-api` |
| `LINK_SECRET` | Signs links and codes. Refuse a default outside local | `nightshift-api` |
| `GEOCODING_API_KEY` | Place names | both web deployments |
| `CONSENT_REQUIRED` | Turns on the strict gate | both web deployments |

With no Twilio settings in local development, print the message to the log instead of sending it. The internal deployment only queues texts; `nightshift-api` sends them.

---

## 10. Build order

| Step | Build | Done when |
|---|---|---|
| 1 | Migration, signed links, SMS queue and sender, webhook | A queued text reaches your phone and shows `delivered` |
| 2 | Traveller phone verification | A wrong code five times locks the code |
| 3 | Invitations, public page, contacts screen | A forwarded link without the code can't accept |
| 4 | Turn on the strict gate | A pending or declined contact can't be chosen or alerted |
| 5 | Move alerts and closing texts, change the voice service | One alert gives exactly one text; "text only" gives no call |
| 6 | Location capture, place names, alert page, purge | The page shows the position with its age, then stops after the journey ends |

Steps 1 to 4 don't touch the voice service.

### Tests

Use a fake sender, as the current tests use a fake Redis. Cover: every state change in 5.3; a pending, declined, revoked or removed contact gets nothing; double SOS sends one text; SOS with Redis down still queues a text; expired, altered and superseded tokens are refused; permissions hide fields in both `call-context` and the alert page; a position update doesn't change `version`.

---

## 11. Risks and choices to confirm

| Item | Detail |
|---|---|
| Missed check-ins still depend on the voice service | It decides that retries ran out. If it is down, no alert opens. SOS does not have this problem |
| Browser location stops when the screen locks | Always show the age. Reliable tracking needs a mobile app |
| Delivery to India | Texts go on the international route from a random sender number. Test on real phones early |
| Trial accounts | **Can't send our texts at all:** [only Twilio's templates, only to verified US numbers](https://www.twilio.com/docs/usage/trials/try-out-sms). Testing needs an upgraded account, and texting unverified numbers also needs an [approved compliance profile](https://www.twilio.com/docs/api/errors/21608). Setup is in the README, "Text messages" |

This design assumes the recommendations in section 8 of the feature document. Please confirm or change them:

1. A journey can't start without an accepted contact.
2. Location sharing is off until the traveller chooses it. Both defaults are on today, so `journey_defaults.share_location` and the `users.location_sharing_default` value need changing.
3. Removing a contact doesn't text them.
4. Invitations last 7 days.
5. Location is deleted 24 hours after a journey.

And two new ones: keep the acceptance code (assumed yes), and use Google for place names (assumed yes).
