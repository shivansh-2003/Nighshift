"""Run one whole campaign on real phones, without the web app: call the traveller, and if needed alert the contact.

    ngrok http 7860                         (in another terminal; its address is VOICE_PUBLIC_URL in .env)
    cd voice-service
    uv run --no-project --python 3.12 --with-requirements requirements.txt \\
        python campaign.py missedThenAlert --traveller +919876543210 --contact +919876543211

Both numbers must be in DIAL_ALLOWLIST. One phone may play both people: the contact is called after the traveller.
The rules (how many calls, the wait, the time limit) are in dummy/campaigns.json. Ctrl-C hangs up and stops.

To try a restart, add --redis redis://localhost:6379/9 and give the same command again after stopping: it carries on.
Never point it at the web app's Redis, or it would take that app's check-ins.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import sys
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import httpx
import uvicorn
from dotenv import load_dotenv
from fakeredis import FakeAsyncRedis
from loguru import logger
from redis.asyncio import Redis
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client

from dialer.api import NightShiftApi
from dialer.consumer import CHECKINS, SOS
from dialer.line import phoneNumber, publicHost
from dialer.store import DIALS, ESCALATIONS
from dummy.layer1 import CAMPAIGNS, Layer1, openRun
from phone import tunnelWorks
from server import REQUIRED, SHUTDOWN_S, TWILIO_TIMEOUT_S, VoiceService, allowedNumbers

NEEDED = [name for name in REQUIRED if name not in ("INTERNAL_API_URL", "INTERNAL_API_TOKEN", "REDIS_URL")]
SHOWN = {"dialled": "dialling", "ringing": "ringing", "answered": "picked up", "streaming": "talking to the bot"}


def tell(line: str) -> None:
    print(f"{datetime.now():%H:%M:%S}  {line}", flush=True)


async def finished(service: VoiceService, layer1: Layer1) -> bool:
    """Nobody is left to call, and every call and alert has its result."""
    busy = await service.redis.zcard(DIALS) + await service.redis.zcard(ESCALATIONS)
    return layer1.settled() and not busy


async def openDials(service: VoiceService) -> dict[str, dict[str, str]]:
    return {key: await service.redis.hgetall(key) for key in await service.redis.zrange(DIALS, 0, -1)}


async def follow(service: VoiceService, layer1: Layer1, server: uvicorn.Server) -> None:
    """Print each call's progress until the campaign is over or the server is told to stop."""
    seen: dict[str, str] = {}
    while not server.should_exit and not await finished(service, layer1):
        for key, dial in (await openDials(service)).items():
            state = dial.get("state", "")
            if state in SHOWN and seen.get(key) != state:
                seen[key] = state
                tell(f"{'Traveller' if dial['purpose'] == 'checkin' else 'Contact'}: {SHOWN[state]}")
        await asyncio.sleep(0.5)


async def main(
    env: Mapping[str, str], rules: dict, traveller: str, contact: str, redis: Any, client: Any, port: int
) -> None:
    env = {**env, "APP_ENV": ""}  # made-up journeys never get production's right to call anyone
    if not {traveller, contact} <= (allowedNumbers(env) or set()):
        sys.exit("Both numbers must be in DIAL_ALLOWLIST in .env, so a typo can't ring a stranger.")
    if await redis.xlen(SOS) or await redis.xlen(CHECKINS):
        sys.exit("This Redis holds the web app's events. Use another one, such as redis://localhost:6379/9.")

    run = await openRun(redis, rules, traveller, contact)
    if await redis.exists(run["key"]):
        tell("Carrying on with the unfinished run of this command.")
    layer1 = Layer1(redis, [run], say=tell)
    api = NightShiftApi("http://layer1", "unused", transport=httpx.MockTransport(layer1.handle))
    service = VoiceService(env, redis, client, api)
    serverId, host = secrets.token_urlsafe(16), publicHost(env["VOICE_PUBLIC_URL"])

    async def whoAmI() -> dict[str, str]:
        return {"server": serverId}

    service.app.get("/campaign")(whoAmI)
    config = uvicorn.Config(
        service.app, host="localhost", port=port, log_level="warning", timeout_graceful_shutdown=SHUTDOWN_S
    )
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())
    done = False
    try:
        while not server.started and not serving.done():
            await asyncio.sleep(0.05)
        if not await tunnelWorks(host, serverId, "/campaign"):
            print(f"https://{host} doesn't lead to this server, so I didn't dial. Is `ngrok http {port}` running?")
            return
        layer1.ready.set()  # from here on, phones may ring
        await follow(service, layer1, server)
        done = await finished(service, layer1)
        tell(f"Result: {layer1.result()}")
    finally:
        ringing = [d["call_sid"] for d in (await openDials(service)).values() if d.get("call_sid")]
        await asyncio.gather(*(service.dialer.hangUp(sid) for sid in ringing), return_exceptions=True)
        server.should_exit = True
        await serving
        if done:  # last, or a late event would save it again
            await layer1.forget()


if __name__ == "__main__":
    load_dotenv()
    parser = argparse.ArgumentParser(description="Run one dummy campaign on real phones.")
    parser.add_argument("campaign", choices=CAMPAIGNS)
    parser.add_argument("--traveller", type=phoneNumber, required=True, help="who is asked if they are okay")
    parser.add_argument("--contact", type=phoneNumber, required=True, help="who is alerted")
    parser.add_argument("--redis", help="keep the campaign here instead of in memory, to survive a restart")
    parser.add_argument("--port", type=int, default=7860)
    args = parser.parse_args()
    if missing := [name for name in NEEDED if not os.getenv(name)]:
        parser.error(f"missing in .env: {', '.join(missing)}")
    logger.remove()
    logger.add(sys.stderr, level=os.getenv("LOG_LEVEL", "WARNING"), diagnose=False)
    store = Redis.from_url(args.redis, decode_responses=True) if args.redis else FakeAsyncRedis(decode_responses=True)
    twilio = Client(
        os.environ["TWILIO_ACCOUNT_SID"],
        os.environ["TWILIO_AUTH_TOKEN"],
        http_client=TwilioHttpClient(timeout=TWILIO_TIMEOUT_S),
    )
    try:
        asyncio.run(main(os.environ, CAMPAIGNS[args.campaign], args.traveller, args.contact, store, twilio, args.port))
    except KeyboardInterrupt:
        pass
