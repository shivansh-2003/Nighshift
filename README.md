# NightShift web app

Travellers sign in, save emergency contacts and their usual settings, create journeys by form or by voice, watch them on a dashboard, and change an active journey mid-way. The voice service in `voice-service/` will place the check-in and alert calls through the [internal API](docs/INTERNAL_API.md). Check-in calls, retries, and the text and call to the contact are built and tested with a pretend phone line; no real phone has been called yet.

- `web-service/`: FastAPI, SQLAlchemy (async), Postgres, Pipecat voice. All journey rules live in `app/domain/`; REST routes, voice tools and the internal API call into it.
- `voice-service/`: Pipecat, LangGraph and Twilio phone calls. See [the dialer](docs/Outbound-Dialer.md), [the agent](docs/Agent-Processing-Layer.md) and [the audio layer](docs/Audio-Processing-Layer.md).
- `web/`: Next.js 16 (App Router), Tailwind 4, Pipecat browser client.
- `docs/`: the [build spec](docs/NightShift-WebApp-Build-Spec.md), [decisions](docs/DECISIONS.md), [internal API](docs/INTERNAL_API.md).

## Prerequisites

[uv](https://docs.astral.sh/uv/), Node 24 with corepack (`corepack enable` provides pnpm), and Postgres 17.

## Configuration

- **Secrets go in `.env` at the repo root:** API keys, the Langfuse keys and the Neon `DATABASE_URL`. Run `cp .env.example .env` and fill in what you use. The file is git-ignored, and the backend finds it from any working directory.
- **Every other setting lives in `web-service/app/core/config.py`,** with a local-dev default and a comment. That covers speech providers, token lifetimes, the rate limit, URLs and the worker. Override any of them with an environment variable of the same name, for example `STT_PROVIDER=assemblyai` or, on Render, `APP_ENV=production`.
- **The web app** has one setting, `API_ORIGIN`; set it in `web/.env.local` or on Vercel.

## Database

**Neon (cloud).** Create a project on Postgres 17. In **Connect**, turn **Connection pooling** off and copy the connection string into `.env` as `DATABASE_URL`, exactly as Neon prints it (`postgresql://…?sslmode=require&channel_binding=require`). The backend converts it for asyncpg. Use the direct host (no `-pooler`): one backend instance's connection pool fits comfortably under Neon's limit.

For tests, create a Neon branch (or use a local database) and set `TEST_DATABASE_URL`. **The tests truncate every table**, so never point that at real data.

**Local.** Either of these creates the `nightshift` and `nightshift_test` databases:

```sh
docker compose up -d
# or, with a local Postgres:
createuser -s nightshift && psql -c "alter user nightshift password 'nightshift'" postgres
createdb -O nightshift nightshift && createdb -O nightshift nightshift_test
```

## Run it

```sh
cp .env.example .env                       # add your keys; leave DATABASE_URL unset for local Postgres

cd web-service
uv sync                                    # or: pip install -r requirements.txt
uv run alembic upgrade head                # creates or updates the tables
uv run fastapi dev                         # http://localhost:8000, docs at /docs

cd web                                     # in another terminal
pnpm install
pnpm dev                                   # http://localhost:3000
```

The web app forwards `/api/*` to the API (`API_ORIGIN`, default `http://localhost:8000`), so cookies stay first-party. The voice websocket goes straight to `PUBLIC_WS_BASE`.

**Voice** needs `OPENAI_API_KEY` plus keys for the chosen `STT_PROVIDER` and `TTS_PROVIDER` (Sarvam by default). Set the Langfuse keys to trace them (see Observability).

**Text messages**: invitations, codes and alerts. Without Twilio settings each text is only written to the API's log, so nothing here is needed for local work ([setup](#text-messages-twilio)).

**Voice service**: a call with a dummy journey, by default the contact alert. Put `SCENARIO=checkin` before `python bot.py`, or add `--checkin` to `phone.py`, for the traveller's check-in. It needs `OPENAI_API_KEY` and `ASSEMBLYAI_API_KEY`; the phone version also needs the Twilio values and a public ngrok address ([setup](docs/Outbound-Dialer.md#21-place-a-call-today)).

```sh
cd voice-service
uv run --no-project --python 3.12 --with-requirements requirements.txt python bot.py     # http://localhost:7860/client
uv run --no-project --python 3.12 --with-requirements requirements.txt python phone.py +919876543210 --url https://your-name.ngrok-free.app
```

**Whole campaign, without the web app**: calls the traveller up to three times, then texts and calls the contact. Both numbers must be in `DIAL_ALLOWLIST`; the rules are in `voice-service/dummy/campaigns.json`.

```sh
cd voice-service
uv run --no-project --python 3.12 --with-requirements requirements.txt \
    python campaign.py missedThenAlert --traveller +919876543210 --contact +919876543211
```

**Real calling service**: calls travellers when a check-in is due, and texts and calls the contact when something is wrong. It needs the settings in `.env.example` and only reaches numbers in `DIAL_ALLOWLIST` ([how it works](docs/Outbound-Dialer.md#23-the-service-as-built)).

```sh
cd voice-service
uv run --no-project --python 3.12 --with-requirements requirements.txt python server.py
```

**Fake calling service**: places pretend check-in calls with random outcomes against active journeys.

```sh
cd web-service && uv run python scripts/fake_calling_service.py --token dev-token-1
```

## Text messages (Twilio)

`web-service` sends its texts through the Messages API from [Twilio's SMS quickstart](https://www.twilio.com/docs/messaging/quickstart). No real text has been sent yet.

**You need an upgraded account.** A [trial](https://www.twilio.com/docs/usage/trials/try-out-sms) sends only Twilio's own templates, not our words, and only to verified US numbers.

1. Upgrade the account. Until Twilio approves its [primary compliance profile](https://www.twilio.com/docs/trust-hub/profiles/primary-compliance-profiles), it can text only [numbers you verify](https://1console.twilio.com/us1/develop/phone-numbers/manage/verified). That is enough for testing; real contacts need the approval.
2. Buy a number that can send SMS. To use the same number for calls to India, it needs voice too and must not be Indian.
3. In the Console, allow India under **Messaging > Settings > [Geo permissions](https://console.twilio.com/us1/develop/sms/settings/geo-permissions)**.
4. Copy the **Account SID** and **Auth Token**, and [create an API key](https://www.twilio.com/docs/iam/api-keys/keys-in-console). Its secret is shown only once.
5. Fill in the root `.env`:

```sh
TWILIO_ACCOUNT_SID=AC...
TWILIO_API_KEY=SK...                       # sends the texts
TWILIO_API_SECRET=...
TWILIO_AUTH_TOKEN=...                      # checks delivery results; also sends if there is no API key
TWILIO_FROM_NUMBER=+12025550100            # the number you bought, not your own mobile
SMS_ALLOWLIST=+919876543210                # outside production only these get texts; empty means nobody
```

6. Send yourself one text. It prints Twilio's id (`SM...`):

```sh
cd web-service
uv run python -c "import asyncio, uuid; from app.core import twilio; print(asyncio.run(twilio.send('+919876543210', 'NightShift test', uuid.uuid4())))"
```

**Delivery results** (`delivered`, `failed`) need an address Twilio can reach. Run `ngrok http 8000` and set `PUBLIC_API_BASE` to the `https://` address it prints. Without it texts still go out, but stay at `sent`. Nothing has to be configured on the number itself.

| It says | Usually means |
|---|---|
| `not_allowlisted` | The number isn't in `SMS_ALLOWLIST` |
| `20003` | Wrong SID, API key or token |
| `21408` | The country isn't allowed under Geo permissions |
| `21606`, `21659` | `TWILIO_FROM_NUMBER` isn't a Twilio number that can send SMS |
| `21608` | The number isn't verified, and the account is a trial or has no approved compliance profile |

**In India** [the sender shows as a random number and people can't reply](https://www.twilio.com/en-us/guidelines/in/sms), so every text names NightShift and stopping works through its link.

> The voice service still sends its own alert text. Until that is removed, a contact on both `SMS_ALLOWLIST` and `DIAL_ALLOWLIST` gets two.

## Tests

```sh
cd web-service
uv run pytest                              # uses TEST_DATABASE_URL (default: local nightshift_test)
uv run ruff check . && uv run mypy app/domain

cd voice-service                           # needs no keys
uv run --no-project --python 3.12 --with-requirements requirements.txt python -m pytest -q

cd web
pnpm lint && pnpm typecheck
pnpm e2e                                   # Playwright; needs the API running, starts the web app itself
```

The e2e tests sign up a new user each time, so run the API with a generous auth limit for them: `AUTH_RATE_LIMIT_PER_MIN=1000 uv run fastapi dev > api.log 2>&1`. The contact tests read links and codes from `web-service/api.log` (or `API_LOG`), and are skipped without it.

**LLM eval** (not in CI; calls the real model; a Langfuse experiment when the keys are set):

```sh
cd web-service && uv run python -m evals.journey_nlu          # English must pass
uv run python -m evals.journey_nlu --only hi               # Hindi and Hinglish
```

## Observability (Langfuse)

Set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` in `.env` (from your Langfuse project's settings). Without the keys nothing is traced and nothing is sent.

- **Voice sessions:** one trace per session, named `web_create_journey` or `web_modify_journey`. It holds the conversation, every turn, and the STT, LLM and TTS spans with time-to-first-byte and token usage. Each trace carries the internal user id, the session id, tags (`stt:…`, `tts:…`) and metadata (`journey_id`, `language`, providers), so you can filter by user, journey or provider.
- **Evals:** `evals.journey_nlu` runs as a Langfuse experiment called `journey-nlu`. Each utterance gets a trace (its model calls recorded as generations) and a `tool_calls_correct` score; the run prints a link to compare it with earlier runs.
- **Privacy:** phone numbers are replaced with `[phone]` in every span before export, transcripts and prompts included. Traces never carry emails or phone numbers as attributes. Numbers spoken as words aren't caught.

The setup is in `web-service/app/core/observability.py`.

## Dependencies

`web-service/pyproject.toml` and `uv.lock` are the source of truth for the locked environment. `web-service/requirements.txt` is a short list of direct runtime dependencies for pip-based installs. Keep its entries aligned with the runtime dependencies in `pyproject.toml`.

## Changing the API

After changing request or response models in the backend, regenerate the frontend types:

```sh
cd web && pnpm gen:api                     # writes lib/api-types.ts
```

## Deploying

See spec §13. In short: the backend goes on a paid Render instance (it runs the scheduler and holds voice websockets) and the frontend on Vercel with `API_ORIGIN` pointing at the backend. Set `APP_ENV=production`, a real `JWT_SECRET` and `INTERNAL_API_TOKENS`; the app refuses to start with the defaults outside `local`. Set `DATABASE_URL` to the Neon direct connection string. Deploy with `render.yaml` (a public API without `/internal`, a private `nightshift-internal` service for the voice service, and Redis). Run `cd web-service && uv run alembic upgrade head` before each deploy (Render's pre-deploy command). On a database that already has the tables (Neon today), run `uv run alembic stamp 0001` once first, so only newer revisions apply.

The worker checks the database every 30 seconds, so the Neon compute never scales to zero while the backend runs. Budget for a compute that's always on.
