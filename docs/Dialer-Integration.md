# Dialer integration: call a phone from your laptop

How to connect the voice service to Twilio and place one call to a number you choose. Checked on 25 Dec 2026 against `voice-service/phone.py` and the Twilio and ngrok docs. The script has passed a simulated Twilio call; a real one has not been made yet.

The design of the full dialer (retries, escalation, check-ins) is in [`Outbound-Dialer.md`](Outbound-Dialer.md).

> **You need an upgraded (paid) Twilio account.** Twilio's trial blocks `<Stream>`, the feature that carries call audio to our bot. A trial also only calls verified numbers in your sign-up country, from a shared number. Click **Upgrade your account** in the Twilio console.

## 1. The pieces

| Piece | What it does |
|---|---|
| `phone.py` | Runs on your laptop. Asks Twilio to call, then listens and talks |
| Twilio | Rings the phone and carries the audio |
| ngrok | Gives your laptop a public web address, so Twilio can reach it |

```mermaid
flowchart LR
    P["phone.py<br/>localhost:7860"] -- "1. call this number" --> T["Twilio"]
    T -- "2. rings" --> H["Phone"]
    T <-- "3. call audio" --> N["ngrok<br/>https://your-name.ngrok-free.app"]
    N <--> P
```

**Why ngrok?** `localhost` means "this computer", so for Twilio it points at Twilio's own machine, not yours. ngrok runs on your laptop and passes everything sent to its public address on to a port you pick. It is only for testing from your laptop: once the voice service is hosted (Render is the plan), it has its own public address and ngrok goes away.

## 2. Set up once

### 2.1 Get your Twilio number

This is the number the call comes **from**.

1. In the [Twilio console](https://console.twilio.com), open **Communications > Phone numbers & senders > Phone Numbers**.
2. If you already own a number there, copy it. If not, click **Buy a phone number** and choose one that supports **Voice**.
3. **Calling India?** The number must be from another country, for example the US. Twilio can't call India from an Indian number.

You don't need to set a webhook or URL on the number. `phone.py` sends Twilio the address with each call.

### 2.2 Allow the country you are calling

Open [Voice Geographic Permissions](https://www.twilio.com/console/voice/calls/geo-permissions) and enable the country of the phone you will call. Otherwise Twilio refuses with error 21215.

### 2.3 Fill in `.env`

The Account SID and Auth Token are on the console's home page. Put these in the `.env` at the **repo root**, not in `voice-service/`:

```sh
TWILIO_ACCOUNT_SID=        # starts with AC
TWILIO_AUTH_TOKEN=         # secret: never paste it in a chat or commit it
TWILIO_FROM_NUMBER=        # your Twilio number, like +12025550100, no spaces
VOICE_PUBLIC_URL=          # optional: your ngrok address, so you can leave out --url
```

`OPENAI_API_KEY` and `ASSEMBLYAI_API_KEY` must be there too.

The number you call **to** doesn't go in `.env`. You type it in the command each time.

### 2.4 Install ngrok

Create a free account at [ngrok.com](https://ngrok.com), copy your token from [the dashboard](https://dashboard.ngrok.com/get-started/your-authtoken), then:

```sh
brew install ngrok
ngrok config add-authtoken YOUR_AUTHTOKEN
```

The free plan gives you one address that stays the same after a restart, so it is worth saving as `VOICE_PUBLIC_URL`.

## 3. Place a call

Stop `bot.py` first if it is running, because it uses the same port.

**Terminal 1**, leave it running:

```sh
ngrok http 7860
```

Copy the `https://` address it shows.

**Terminal 2**, with the number to call (country code first) and that address:

```sh
cd voice-service
uv run --no-project --python 3.12 --with-requirements requirements.txt \
    python phone.py +919876543210 --url https://your-name.ngrok-free.app
```

What happens:

1. The script checks that the ngrok address leads to it. If not, it doesn't dial.
2. It prints who you are playing (Priya) and what the bot knows about "Asha".
3. The phone rings for up to 30 seconds.
4. When you answer, the bot says it is NightShift and asks "Am I speaking with Priya?" Say "Yes, speaking".
5. When the conversation ends, the bot hangs up and the script stops. Ctrl-C hangs up early.

Call your own phone first. Anyone else would hear an urgent safety alert that isn't real.

## 4. If it doesn't work

| What you see | What to do |
|---|---|
| `missing in .env: ...` | Fill in those names in the root `.env` |
| `write it with the country code` | Start the number with `+` and the country code |
| `doesn't lead to this server, so I didn't dial` | Start ngrok, and check the address and port (7860) |
| `address already in use` | Stop `bot.py` or the other program on port 7860 |
| `Twilio refused: ... (error 21215)` | Enable the country (§2.2) |
| `Twilio refused:` with another error | Open the link it prints. Check the SID, token and from number first |
| A voice says a verb is "not available on trial accounts" | Upgrade the Twilio account |
| `answered but its audio never reached this server` | Check that the account is upgraded, then look at the Twilio console's error logs |
| `Refused a connection without a valid Twilio signature` | Use the Auth Token of the same account as the SID. If it is right, the script's check may need a fix: this is the first real test of it |
| `Call status: busy`, `no-answer` or `failed` | The call didn't connect. Try again, or check the call in the Twilio console |

Each answered call writes a log to `voice-service/logs/phone_*.log`. It contains what was said, so treat it as private.

## 5. What this doesn't do yet

It uses made-up journey data, places one call at a time, and doesn't retry, detect voicemail through Twilio, send texts, or start calls from the web app. The build order is in [`Outbound-Dialer.md`](Outbound-Dialer.md) §10.

## Sources

- Twilio: [trial limits for voice](https://www.twilio.com/docs/usage/trials/try-out-voice), [trial accounts](https://www.twilio.com/docs/usage/trials), [phone numbers](https://www.twilio.com/docs/numbers-and-senders/phone-number-senders), [error 21215](https://www.twilio.com/docs/api/errors/21215), [calling India](https://www.twilio.com/en-us/guidelines/in/voice)
- ngrok: [getting started](https://ngrok.com/docs/getting-started), [free plan limits](https://ngrok.com/docs/pricing-limits/free-plan-limits)
