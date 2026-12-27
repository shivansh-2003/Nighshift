# NightShift voice service: goal and build plan

Written on 27 Dec 2026 against commit `7ba95d9`. To learn how the current code works, read [`Voice-Service-Code-Guide.md`](Voice-Service-Code-Guide.md).

- **Part A** explains what we want, without technical detail.
- **Part B** compares that with the code we have.
- **Part C** is the technical plan, step by step.

---

# Part A: What we want

## 1. The goal

A person is travelling. NightShift phones them to ask if they are okay. If they don't answer after 2 or 3 calls, NightShift phones their emergency contact, explains what happened and answers questions.

We build this **without the web app for now**. Dummy data takes its place, so we can get the calls right first.

## 2. The four layers

| Layer | Job | Plan |
|---|---|---|
| **1. Context** | Knows the journey, the people and the rules | **Dummy for now.** The real one comes later |
| **2. Audio processing** | Listens and speaks | Built. Tune it on real phone calls |
| **3. Agent processing** | Decides what to say | Built. The traveller's part becomes simpler |
| **4. Transport** | Places the calls and carries the sound | Built. **Not yet tried on a real phone** |

```mermaid
flowchart TB
    L1["Layer 1: Context (dummy)<br/>who to call, how often, who is the emergency contact"]
    L4["Layer 4: Transport<br/>dialer and phone line"]
    L2["Layer 2: Audio<br/>hears and speaks"]
    L3["Layer 3: Agent<br/>decides what to say"]
    P["Phone"]

    L1 -- "start a campaign" --> L4
    L4 <-- "rings, carries sound" --> P
    L4 <--> L2
    L2 <--> L3
    L4 -- "what happened" --> L1

    style L1 fill:#f3f4f6,stroke:#6b7280,stroke-dasharray: 5 5,color:#111
```

A **campaign** is one run of the whole flow for one traveller: who to call, how many times, how long to wait, and whom to alert.

## 3. The flow

```mermaid
flowchart TD
    S(["Campaign starts"]) --> C["Call the traveller"]
    C --> A{"Picked up?"}
    A -- yes --> Q["'Are you okay?'"]
    Q -- "yes" --> OK(["Safe. Finished."])
    Q -- "no, or help" --> E
    Q -- "no clear answer" --> N
    A -- "no, busy or voicemail" --> N{"Calls left, and still<br/>inside the time limit?"}
    N -- "yes: wait a little" --> C
    N -- no --> E["Alert the emergency contact:<br/>a text, then a call"]
    E --> V["Full voice bot conversation"]
    V --> D(["Result saved. Finished."])
```

## 4. Two very different conversations

| | Traveller | Emergency contact |
|---|---|---|
| Purpose | Get a clear yes or no | Explain, answer, agree on an action |
| Style | **Fixed script** | **Full conversation** |
| Uses the AI model | **No** | Yes |
| Agents | None: one simple flow | Greeting, briefing, questions, closing |
| Length | A few seconds | A few minutes |

**The traveller's call:**

```mermaid
flowchart LR
    G["'Hi, it's NightShift.<br/>Are you okay?'"] --> R{"Answer"}
    R -- "clear yes" --> S(["Safe, goodbye"])
    R -- "clear no" --> H(["Alert the contact"])
    R -- "danger words" --> K["'Do you need help?'"]
    K -- "clear no" --> S
    K -- "anything else" --> H
    R -- "unclear" --> AG["Ask again,<br/>a few times at most"]
    AG --> R
    AG -- "still unclear" --> M(["Counts as a missed call"])
```

"Static" means the bot never makes up a sentence. It still has to understand different ways of saying yes and no, and it does that with word rules.

## 5. What "done" looks like

One command starts a campaign on real phones, and all of these work:

1. The traveller answers "I'm fine". Nobody else is called.
2. The traveller never answers. After the last call, the contact's phone rings.
3. The traveller says "help". The contact's phone rings at once.
4. The contact answers and has the full conversation.
5. The service is restarted halfway. Nobody is forgotten or called twice by mistake.

---

# Part B: What we have and what is missing

## 6. Good news: most of the flow exists

I tested your main flow with the current code and a fake phone line. With 3 calls allowed and nobody answering, it placed **3 calls to the traveller, then one text and one call to the contact**, and did not call the traveller a fourth time. When the traveller was safe, it stopped after one call.

So we should connect and simplify what exists, not write a new dialer.

| You asked for | State | What is missing |
|---|---|---|
| Trigger and connect a call | **Built, not proven** | Twilio settings in `.env`, and a first real call |
| Start from a dummy campaign | **Missing** | `server.py` needs the web app and Redis. Only the tests have a stand-in |
| Call the traveller 2 or 3 times | **Built** | A campaign that sets the numbers |
| Stop after a time limit | **Missing** | Today only the number of calls counts |
| Alert the emergency contact | **Built** | A test on real phones |
| Static traveller call, no AI | **Partly** | It has fixed lines but also asks the AI model |
| Full conversation with the contact | **Built** | Works in the browser. Not tried on a phone |
| Save what happened | **Built** | Somewhere to see it without the web app |

## 7. Problems to fix on the way

1. **The bot promises another contact.** It says "I'll try another contact", but there is only one. It must not say this.
2. **Some answers are misread by the word rules alone.** I tried them without the AI model. All 20 existing check-in examples gave an acceptable result, but these did not:

   | Answer to "Are you okay?" | Word rules say | Should be |
   |---|---|---|
   | "Yes, who is this?" | Safe | Ask again |
   | "Yes, tell me" | Safe | Ask again |
   | "Hello, yes" | Safe | Ask again |
   | "Fine" or "Okay" | Unclear | Safe |

   Today the AI model is a second check on these. **We must fix the rules before removing it.**
3. **If the contact is never reached, the flow just stops** after 3 calls and writes a log line. That is acceptable for the dummy stage, not for real users.

---

# Part C: Technical plan

## 8. Design

**Main idea:** `VoiceService` in `server.py` already receives its Redis, Twilio client and web app client from outside. We give it a dummy web app and leave the dialer almost unchanged. Later, the real layer 1 replaces the dummy with no change to the dialer.

```mermaid
flowchart LR
    CMD["campaign.py<br/>(new)"] --> VS["VoiceService<br/>server.py"]
    subgraph L1["Layer 1"]
        DUMMY["dummy/layer1.py<br/>(new)"]
        REAL["web-service<br/>(later)"]
    end
    VS -- "NightShiftApi" --> DUMMY
    VS -. "same interface" .-> REAL
    VS --> DIAL["dialer/<br/>calls, retries, escalation"]
    DIAL --> TW["Twilio"]
    DIAL --> CI["CheckInCall<br/>static"]
    DIAL --> CC["ContactCall<br/>full agents"]
```

### Files

| File | Change |
|---|---|
| `campaign.py` | **New.** The command that runs one campaign and prints the result |
| `dummy/layer1.py` | **New.** Answers the same requests as the web app, from memory. Based on `FakeWeb` in `tests/fakes.py` |
| `dummy/campaigns.json` | **New.** Dummy people and rules, without real phone numbers |
| `agent/checkin/graph.py`, `answers.py`, `scripts.py` | Remove the model and improve the word rules |
| `agent/service.py` | Create the model only when a conversation needs it. Today it needs an OpenAI key even if unused |
| `dialer/checkins.py` | Add the time limit |
| `agent/scripts.py`, `prompts.py` | Remove the "another contact" promise |
| `phone.py` | Add an option to ring with the check-in instead of the alert |

### Campaign settings

```json
{
  "missedThenAlert": {
    "scenario": "checkin",
    "callAttempts": 3,
    "retryGapMin": 2,
    "timeLimitMin": 10
  }
}
```

- `callAttempts` is the **total** number of calls. The code counts *retries*, so 3 calls means `retry_attempts: 2`.
- Real phone numbers come from the command line or `.env`, never from this file, so they aren't committed.
- Each call rings for up to 30 seconds (`RING_S`).

### The time limit

After a missed call, alert the contact if either is true:

- all calls are used; or
- the next call would start after the time limit.

This check belongs in `CheckIns.report()`, next to the existing one for the number of calls. It needs no extra timer. The start time and limit come from layer 1, so they survive a restart when Redis does.

### Which results lead where

| Result of the traveller's call | Next step |
|---|---|
| `confirmed_safe` | Finish |
| `help_requested` | Alert the contact now |
| `no_answer` (also busy, declined, voicemail) | Call again, or alert if none are left |
| `uncertain` (unclear or silent) | Same as missed |
| `failed`, `unreachable` | Same as missed |

## 9. Build order

> **Parked on 27 Dec 2026: real Twilio testing.** It waits for the Twilio account upgrade. Still open: the Twilio setup in step 1, the first `phone.py` call, the never-answers campaign on real phones, and the phone tests of the contact call. Come back to these before calling the voice service finished. Work moves to the web service meanwhile.

Each step ends with something you can see working. Finish one before starting the next.

```mermaid
flowchart LR
    S1["1. One real<br/>phone call"] --> S2["2. Dummy<br/>campaign"]
    S2 --> S3["3. Static<br/>traveller call"]
    S3 --> S4["4. Retries,<br/>time limit, alert"]
    S4 --> S5["5. Contact<br/>conversation"]
    S5 --> S6["6. Make it<br/>reliable"]
    S6 -.-> S7["Later: real<br/>layer 1"]
```

### Step 1: trigger and connect one real call

**This is the main goal, and everything else depends on it.** The code is ready in `phone.py`.

*You:*

- [ ] Use a paid Twilio account. A trial blocks `<Stream>`, which carries the sound to our bot.
- [ ] Get a Twilio number with voice. **To call India, it must be a number from another country.**
- [ ] Allow the country you will call, under Voice Geographic Permissions.
- [ ] Add `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_FROM_NUMBER` to the root `.env`.
- [ ] Install ngrok, run `ngrok http 7860`, and save the address as `VOICE_PUBLIC_URL`.

*Code:*

- [ ] Run `phone.py` to your own phone and fix what breaks.
- [x] Add the check-in option to `phone.py`.

**Done when** your phone rings, the bot and you hear each other, you can interrupt it, and it hangs up by itself.

**Watch for:** the Twilio signature check on the audio connection, speech recognition at phone quality, and the delay before each reply. None has been tried on a real line.

### Step 2: start from a dummy campaign

- [x] Write `dummy/layer1.py` with the seven requests the dialer uses: due, call-context, claim, started, outcome, escalate, events.
- [x] Make it respect the wait between calls. The test version ignores it.
- [x] Write `campaign.py`. It uses an in-memory Redis by default, or the one given with `--redis`. (Not `REDIS_URL`: that is the web app's, and the campaign would take its events.)
- [x] Keep `DIAL_ALLOWLIST` active, so only your own numbers can ring.
- [x] Print a timeline: dialled, ringing, answered, result, next step.

```sh
python campaign.py missedThenAlert --traveller +91... --contact +91...
```

**Done when** one command calls the traveller's phone and prints the result, with no web app running.

### Step 3: make the traveller's call static

- [x] First, add the misread answers from section 7 as tests. They must fail.
- [x] Improve `wordsSay()` until they pass. A "yes" followed by a question isn't an answer.
- [x] Add word rules for "hold on" and for someone else answering. The model handles these today.
- [x] Remove the model call from `ask()`.
- [x] Use only fixed lines, including one for "Who is this?".

**Done when** the check-in runs without an OpenAI key, answers with no model delay, and passes every check-in example.

**Safety rule:** when the words aren't clearly safe, never record "safe". Ask again, and in the end treat it as missed.

### Step 4: retries, time limit and alert

- [x] Add the time limit to `CheckIns.report()`.
- [x] Test: never answers, answers the second time, voicemail, declined, busy, and time limit reached before the last call.
- [ ] Run the never-answers case on real phones.

**Done when** ignoring every call makes the contact's phone ring, and answering "I'm fine" on the second call stops everything.

One phone can play both roles, because the contact is called after the traveller's call has ended.

### Step 5: the contact conversation on a real phone

- [x] Remove the "I'll try another contact" promise, from the spoken lines and the question "Or should I try someone else?".
- [ ] Go through all four stages by phone: greeting, briefing, questions, closing.
- [ ] Try the hard cases: someone else answers, interruptions, "repeat that", silence, voicemail, hanging up.
- [ ] Tune the pauses in `audio/settings/presets.py`.
- [x] Run the model checks: `python -m agent.evals`.

**Done when** all the cases end with the right result, and nobody but the contact hears any details.

### Step 6: make it reliable

- [x] Use a real Redis and restart the service at each stage of a campaign.
- [x] Run two campaigns at once.
- [x] Decide what happens when the contact is never reached.
- [x] Run the voice service tests in CI.
- [x] Update `README.md` and the code guide.

**Done when** all five points in section 5 pass.

### Later: not in this plan

The real layer 1, several emergency contacts, live location, a second language, safe words, and hosting.

## 10. Choices I made for you

The plan uses these unless you say otherwise. All are easy to change.

| Question | Default | Reason |
|---|---|---|
| How many calls to the traveller? | 3 in total | You said 2 or 3 |
| Wait between calls? | 2 minutes | Quick, but gives time to pick up |
| Time limit? | 10 minutes | Three missed calls take about 6 minutes, so it is a safety net |
| Picked up, but unclear or silent? | Counts as missed | Calls again before alarming the contact |
| Said "help"? | Alert at once | Waiting could be dangerous |
| Text the contact before calling? | Yes | Already built, and a failed text doesn't stop the call |

## 11. Risks

| Risk | What we do |
|---|---|
| No real call has been made, so problems may be hidden | Step 1 comes first |
| Carriers in India may block many short calls | Test with few calls, only to people who agreed |
| Without the AI model, unusual cries for help are understood less well | Unclear never counts as safe, and it ends in an alert |
| Someone else says "yes" on the traveller's phone | Word rules catch "this is her friend", but not a plain "yes". A question such as "Is this Asha?" would help. Decide in step 3 |
| Real people get a false alarm during testing | `DIAL_ALLOWLIST` holds only our own numbers |

## Sources

- [Twilio: trial limits for voice](https://www.twilio.com/docs/usage/trials/try-out-voice)
- [Twilio: calling India](https://www.twilio.com/en-us/guidelines/in/voice)
