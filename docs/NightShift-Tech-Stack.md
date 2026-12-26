# NightShift: Tech Stack

**Product:** Voice-first personal safety companion
**Context:** Twilio Voice AI Hackathon, Track 1 (Voice AI Agent)
**Status:** Draft v1, 12 Dec 2026. Facts checked against vendor docs on this date.

Legend: **Decided** = chosen by you. **Explore** = you named candidates, pick after a bake-off. **Open** = not decided yet; a recommendation is given.

---

## 1. Stack at a glance

| Layer | Choice | Status |
|---|---|---|
| Voice orchestration | Pipecat (cascaded STT → LLM → TTS pipeline) | Decided |
| LLM | OpenAI `gpt-6-luna` (only LLM) | Decided |
| STT | AssemblyAI / Sarvam / Smallest AI / ElevenLabs | Phone calls (`voice-service`): AssemblyAI. Web app: set by `STT_PROVIDER` |
| TTS | Sarvam / Smallest AI / ElevenLabs (+ AssemblyAI TTS-1) | Phone calls: AssemblyAI. Web app: set by `TTS_PROVIDER` |
| Agent / dialog orchestration | LangGraph inside Pipecat | Decided for phone calls, built for the contact alert |
| Backend framework | FastAPI (+ Pydantic) | Decided |
| Telephony / dialer | Twilio Programmable Voice + Media Streams | Decided |
| SMS (alerts, consent invites) | Twilio Messaging | Implied by Twilio choice |
| Observability | Langfuse (via Pipecat OpenTelemetry tracing) | Decided |
| Deployment, voice backend | Render (recommended over Vercel) | Open, leaning Render |
| Deployment, web frontend | Vercel | Open |
| Database | Postgres | Open |
| Auth | Managed auth | Open |
| Frontend framework | Next.js | Open |
| Check-in scheduler | Durable job queue | Open |
| Maps and location | Browser Geolocation + map SDK | Open |

---

## 2. Decided pieces

### 2.1 Pipecat
- Cascaded pipeline: transport in → VAD/turn detection → STT → LLM (with tools) → TTS → transport out.
- **Iteration 1 transport:** `FastAPIWebsocketTransport` on a FastAPI `/ws` endpoint, consumed by a plain HTML test page. Pipecat's websocket browser examples use `ProtobufFrameSerializer` for this.
- **Iteration 3 transport:** the *same* `FastAPIWebsocketTransport`, with `TwilioFrameSerializer` swapped in. That keeps the browser → phone move small: same pipeline, different serializer and endpoint.
- Pipecat lists all four STT/TTS candidates as first-party, maintained services, so the bake-off is mostly a config swap.

### 2.2 LLM: OpenAI `gpt-6-luna`
- Model id `gpt-6-luna`. Positioned by OpenAI as its most efficient model for focused, high-volume tasks. 1.05M context, text + image in, text out.
- Pricing per 1M tokens: $0.10 input, $0.01 cached input, $0.50 output. Prompt caching supported, so keep the system prompt and tool schemas as a stable prefix.
- **No Realtime API support**, so the cascaded Pipecat pipeline is the right shape (no speech-to-speech path with this model).
- **Gotcha:** on Chat Completions, function calling works only when `reasoning_effort` is `none`. Pipecat's `OpenAILLMService` uses Chat Completions, so set reasoning effort to `none` for the voice loop (it's also what you want for latency). Use the Responses API only for any offline/async reasoning work, such as an incident summary.

### 2.3 FastAPI
- One service hosts: the Pipecat websocket endpoints, Twilio webhooks (TwiML, status callbacks), REST APIs for the web app, and the check-in scheduler worker (or a sibling worker process).

### 2.4 Twilio
- **Outbound check-in calls:** your server calls the Twilio REST API to create a call, with TwiML that `<Connect><Stream>`s to your Pipecat websocket. Pass `journey_id`, `user_id`, `attempt` as `<Parameter>` tags; the bot reads them from `call_data["body"]` after `parse_telephony_websocket`.
- **Audio:** Twilio streams 8 kHz mono. Set `audio_in_sample_rate` and `audio_out_sample_rate` to 8000 in `PipelineParams` to avoid resampling. Some TTS (e.g. Sarvam) ignore `audio_out_sample_rate`; set `sample_rate=8000` on the TTS service itself.
- **Hang-up:** `TwilioFrameSerializer` auto-hangs up on `EndFrame`/`CancelFrame` (needs `call_sid`, `account_sid`, and auth token or API key).
- **Missed check-ins / retries:** drive these from Twilio call status callbacks (`no-answer`, `busy`, `failed`, `completed`) plus Answering Machine Detection, not from the bot. A voicemail pickup must count as a missed check-in.
- **Human transfer (new for you):** set `TwilioFrameSerializer.InputParams(auto_hang_up=False)`. When the bot closes the websocket, `<Connect>` completes and Twilio moves to the next TwiML verb, e.g. `<Dial>` to the trusted contact, or redirect the call into a `<Conference>` for a warm handoff. If the TwiML runs out of verbs, Twilio ends the call, including the transferred leg.
- **India constraints, important for this product:**
  - Outbound calls to Indian numbers can only be made from **non-Indian** Twilio numbers. Caller ID is preserved (E.164).
  - TRAI requires the recipient's consent for the specific purpose. Your Mutual Consent layer (iteration 4) directly supports this.
  - Bursts of short calls can trigger carrier blocks. Keep check-ins reasonably spaced in demos.
  - Twilio trial accounts can only call verified numbers. Fine for the hackathon demo; verify every demo phone.

### 2.5 Langfuse
- Native Pipecat integration via OpenTelemetry: `setup_tracing(...)` with an `OTLPSpanExporter` pointed at Langfuse, then `PipelineTask(..., enable_tracing=True, enable_metrics=True)`.
- One trace per conversation, a span per turn, and child spans for STT, LLM and TTS with TTFB (`metrics.ttfb_ms`), token usage and TTS character counts.
- Add `journey_id`, `call_sid`, `call_type` (check-in / contact / inbound) as trace attributes so you can pull up an incident end to end.
- Turn it on in iteration 1. It doubles as the STT/TTS bake-off scoreboard.

---

## 3. To explore

### 3.1 STT and TTS bake-off

What's been verified about Hindi (needed in iteration 3):

| Provider | STT (streaming) | TTS | Hindi | Notes |
|---|---|---|---|---|
| **Sarvam** | `saaras:v4` via `SarvamRealtimeSTTService` | `bulbul:v4-flash` (set `model` explicitly; Pipecat defaults to v3) | Yes, STT + TTS. `mode="codemix"` for Hinglish | 23 languages + auto-detect. STT takes 8k or 16k linear16. TTS can't emit mu-law; request 8 kHz PCM and let the serializer encode |
| **AssemblyAI** | Realtime models (e.g. `assemblyai-stt-3-7-realtime-agent`) | AssemblyAI-TTS-1 (new) | STT yes: Hindi is one of 32 streaming languages, with native code-switching | Pick the model with `speech_model`; `language_code` doesn't apply to streaming |
| **Smallest AI** | Pulse (realtime over websocket) | Lightning v3.1 Pro | TTS: Hindi confirmed on preview `lightning_v3.1_pro_10_26`. STT Hindi not confirmed on the models page | Check Smallest's supported-languages page before relying on it |
| **ElevenLabs** | Scribe v2 Realtime | Flash / multilingual models | Scribe v2 Realtime covers Indian languages including Hindi | Strongest voice quality; usually highest cost |

**Suggested bake-off (iteration 1, browser):** 15 to 20 scripted utterances from the ideation doc (journey creation, one-sentence modification, "I need help", "I'm home"), in English, Hindi and Hinglish, with background noise. Score on Langfuse TTFB, transcript accuracy on names/places/times, and naturalness. Then **re-run the winners over a real Twilio 8 kHz call in iteration 3**, because phone-band audio changes STT rankings.

**Early recommendation:** Sarvam as the Hindi/Hinglish front-runner for both STT and TTS; ElevenLabs or Smallest AI as the English TTS front-runner. You may end up mixing providers per language (which is also what iteration 5's "voice persona per language" needs).

### 3.2 Agent orchestration: Pipecat built-in vs LangGraph

| | Pipecat Flows (built-in) | LangGraph |
|---|---|---|
| Model | Nodes with per-node prompts + functions; transitions on function calls | General graph/state machine, separate from the audio pipeline |
| Fit for NightShift | Check-in call, contact call, inbound contact assistant are each small, structured flows | Better if journey logic becomes multi-step reasoning across calls |
| Latency | In-pipeline, no extra hop | Extra layer between Pipecat and the LLM; you own streaming glue |
| Effort | Low | Medium to high |

> **Decided since:** LangGraph, for the reasons in [`Agent-Processing-Layer.md`](Agent-Processing-Layer.md) §2. The recommendation below is kept as history; its point about the journey state machine still holds.

**Recommendation:** Pipecat Flows for the in-call conversation. Keep the *journey state machine* (scheduled → active → missed → escalated → completed) in your own FastAPI/DB code, not in either framework, because it spans many calls and must survive restarts. Revisit LangGraph only if iteration 4's contact assistant needs heavier multi-step reasoning.

---

## 4. Open decisions (not chosen yet)

| Decision | Recommendation | Why |
|---|---|---|
| **Voice backend hosting** | **Render** (paid instance, not free tier) | No fixed websocket time limit. 30 s graceful shutdown on deploy (extendable to 300 s) so drain in-flight calls. Free instances sleep when idle, which breaks scheduled check-ins |
| **Why not Vercel for voice** | Use Vercel only for the frontend | Vercel Functions now support websockets, but connections close at max duration: 300 s on Hobby, 800 s on Pro, 30 min in beta. A contact call or long check-in can hit that, and a long-running Pipecat process per call is a poor fit for function billing |
| **Database** | Postgres (Supabase or Neon) | Relational fits users, contacts, consent lifecycle, journeys, check-in attempts, incident timeline |
| **Auth** | Supabase Auth if you pick Supabase; otherwise Clerk | Phone OTP is useful for contact verification later. Note Twilio India doesn't allow voice OTP |
| **Frontend** | Next.js on Vercel | Profile, contacts, journey setup, map, consent invite pages |
| **Check-in scheduler** | Postgres-backed job table + worker (or Redis + `arq`) | Check-ins must survive deploys and restarts. Avoid in-memory `asyncio` timers |
| **Location** | Browser Geolocation API during an active journey | The ideation doc notes reliable background tracking needs a native app later |
| **Maps** | Mapbox or Google Maps JS; Leaflet + OSM if cost matters | Needed in iteration 4 |
| **Local dev tunnel** | ngrok (or Cloudflare Tunnel) | Twilio needs a public `wss://` URL to reach your laptop |
| **Python tooling** | `uv` | Matches the Pipecat examples (`uv run bot.py -t twilio`) |

---

## 5. Stack by iteration

| # | Iteration | Stack introduced |
|---|---|---|
| 1 | **Core voice agent** (browser) | Pipecat + FastAPI `/ws` with `FastAPIWebsocketTransport` + protobuf serializer, HTML test page, `gpt-6-luna` with tool calls for journey intents (create, modify, help, complete), STT/TTS bake-off, Langfuse tracing from day one. Journey state can be in memory |
| 2 | **Web app** | Next.js frontend on Vercel, Postgres, auth, profile, contacts, journey setup, voice commands from the app. Backend moves to Render. Journey state machine and scheduler table in Postgres |
| 3 | **Real phone calls** (hackathon-ready) | Twilio outbound calls + Media Streams via `TwilioFrameSerializer` (same pipeline), 8 kHz tuning, status callbacks + AMD for missed check-ins and retries, durable scheduler, Twilio SMS for escalation, outbound call to the contact. English + Hindi (Sarvam likely). Re-run the STT/TTS bake-off on phone audio |
| 4 | **Two-sided and trustworthy** | Consent invites via Twilio SMS + secure time-limited links, inbound number for the trusted-contact assistant, human handover (`auto_hang_up=False` + `<Dial>`/`<Conference>`), map + last known location, permission checks in tools |
| 5 | **Ultra-advanced** | More languages, per-contact language, voice persona per language (per-language TTS routing), transport-aware prompts, multi-stage journeys |

---

## 6. What's actually new for you

Everything except telephony is familiar ground, so the learning budget goes here:

1. Twilio REST `calls.create` with inline TwiML and `<Parameter>`s.
2. Status callbacks and AMD as the source of truth for "missed check-in".
3. TwiML flow after the stream ends (`auto_hang_up=False` → `<Dial>` / `<Conference>`) for human transfer.
4. India calling rules: non-Indian caller number, consent, verified numbers on trial.
5. Exposing local `wss://` to Twilio via a tunnel.

---

## Sources
- Pipecat Twilio websockets guide: https://docs.pipecat.ai/pipecat/telephony/twilio-websockets
- Pipecat supported services: https://docs.pipecat.ai/server/services/supported-services
- Pipecat Flows: https://docs.pipecat.ai/pipecat/flows/introduction
- OpenAI GPT-6 Luna model page: https://developers.openai.com/api/docs/models/gpt-6-luna
- Langfuse Pipecat integration: https://langfuse.com/integrations/frameworks/pipecat
- AssemblyAI streaming languages: https://www.assemblyai.com/docs/faq/language-support-for-real-time-transcription
- Sarvam Pipecat production guide: https://docs.sarvam.ai/api/integration/pipecat-production-guide
- Smallest AI models: https://docs.smallest.ai/models/documentation/getting-started/models
- ElevenLabs Scribe v2 Realtime: https://elevenlabs.io/blog/introducing-scribe-v2-realtime
- Twilio India voice guidelines: https://www.twilio.com/en-us/guidelines/in/voice
- Vercel WebSockets: https://vercel.com/docs/functions/websockets
- Vercel function duration limits: https://vercel.com/docs/functions/configuring-functions/duration
- Render WebSockets: https://render.com/docs/websocket
