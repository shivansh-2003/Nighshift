"""Call a real phone with the dummy contact alert, or the check-in with --checkin.

One command starts the server, dials, and stops when the call ends.

    ngrok http 7860                         (in another terminal; prints your public https:// address)
    cd voice-service
    uv run --no-project --python 3.12 --with-requirements requirements.txt \\
        python phone.py +919876543210 --url https://your-name.ngrok-free.app

Twilio can't reach localhost, so --url is the tunnel's address. Put it in .env as VOICE_PUBLIC_URL to leave it out.
.env also needs TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER (your Twilio number).
Nothing has to be set in the Twilio console: the call itself tells Twilio where to send the audio.
Ctrl-C hangs up. Logs go to logs/.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, WebSocket
from pipecat.runner.types import WebSocketRunnerArguments
from pipecat.runner.utils import create_transport
from twilio.base.exceptions import TwilioRestException
from twilio.rest import Client

from audio.pipeline import session_log
from bot import dummyCall, printCheatSheet
from dialer.line import ENDED, RING_S, STREAM_PATH, openStream, phoneNumber, publicHost, streamTwiml, timeLimit
from dummy import SCENARIOS, asIfNow

SECRETS = ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER", "OPENAI_API_KEY", "ASSEMBLYAI_API_KEY")
FINISH_S = 15  # after hanging up, the agent still writes its result


class PhoneLine:
    """The server side of one outbound call: only Twilio, and only our own call, gets to open the audio stream."""

    def __init__(self, host: str, authToken: str, converse: Callable[[WebSocket, str], Awaitable[None]]) -> None:
        self.host, self.authToken = host, authToken
        self.converse = converse
        self.serverId = secrets.token_urlsafe(16)
        self.token: str | None = secrets.token_urlsafe(24)  # None once used
        self.opened = False
        self.finished = asyncio.Event()
        self.app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        self.app.get("/health")(self.health)
        self.app.websocket(STREAM_PATH)(self.stream)

    def twiml(self) -> str:
        return streamTwiml(self.host, token=self.token)

    async def health(self) -> dict[str, str]:
        return {"server": self.serverId}

    async def stream(self, websocket: WebSocket) -> None:
        opened = await openStream(websocket, self.host, self.authToken)
        if not opened:
            print("Refused a connection without a valid Twilio signature. Is TWILIO_AUTH_TOKEN right?")
            return
        callSid, parameters = opened
        token = parameters.get("token", "")
        if not self.token or not secrets.compare_digest(token.encode(), self.token.encode()):
            print("Refused a stream with a wrong or already used token.")
            await websocket.close(1008)
            return
        self.token, self.opened = None, True
        try:
            await self.converse(websocket, callSid)
        finally:
            self.finished.set()


async def tunnelWorks(host: str, serverId: str, path: str = "/health") -> bool:
    """Checked before dialling: otherwise a wrong address means someone answers a dead call."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            return (await client.get(f"https://{host}{path}")).json() == {"server": serverId}
    except (httpx.HTTPError, ValueError):
        return False


async def callPhone(client: Client, line: PhoneLine, to: str, stopping: Callable[[], bool], purpose: str) -> str:
    """Dial, follow the call until it ends, and never leave it running. Returns Twilio's last status."""
    # In threads: Twilio's client blocks, which would freeze the audio.
    call = await asyncio.to_thread(
        client.calls.create,
        to=to,
        from_=os.environ["TWILIO_FROM_NUMBER"],
        twiml=line.twiml(),
        timeout=RING_S,
        time_limit=timeLimit(purpose),
    )
    print(f"Dialling. Twilio call {call.sid}")
    status = ""
    try:
        while status not in ENDED and not stopping():
            await asyncio.sleep(1)
            try:
                latest = (await asyncio.to_thread(client.calls(call.sid).fetch)).status
            except (TwilioRestException, OSError) as error:  # a failed look must not end a live call
                print(f"Could not read the call status: {type(error).__name__}")
                continue
            if latest != status:
                print(f"Call status: {latest}")
            status = latest
    finally:
        if status not in ENDED:
            print("Hanging up.")
            await asyncio.to_thread(client.calls(call.sid).update, status="completed")
        if line.opened:
            try:
                await asyncio.wait_for(line.finished.wait(), FINISH_S)
            except TimeoutError:
                print("The conversation didn't finish writing its result. See the log.")
    return status


async def main(to: str, host: str, port: int, scenarioName: str) -> None:
    scenario = asIfNow(SCENARIOS[scenarioName], datetime.now(UTC))

    async def converse(websocket: WebSocket, callSid: str) -> None:
        with session_log(Path(__file__).with_name("logs"), prefix="phone") as log:
            call = dummyCall(scenario, callSid, log, transport="twilio")
            transport = await create_transport(WebSocketRunnerArguments(websocket), call.audio.transport_params())
            await call.run(transport)

    line = PhoneLine(host, os.environ["TWILIO_AUTH_TOKEN"], converse)
    config = uvicorn.Config(line.app, host="localhost", port=port, log_level="warning", timeout_graceful_shutdown=5)
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())
    while not server.started and not serving.done():
        await asyncio.sleep(0.05)
    try:
        if not await tunnelWorks(host, line.serverId):
            print(f"https://{host} doesn't lead to this server, so I didn't dial. Is `ngrok http {port}` running?")
            return
        printCheatSheet(scenario)
        client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
        status = await callPhone(client, line, to, lambda: server.should_exit, scenario["purpose"])
        if status == "completed" and not line.opened:
            print("The call was answered but its audio never reached this server. See Twilio console > Monitor > Logs.")
    except TwilioRestException as error:
        print(f"Twilio refused: {error.msg} (error {error.code}, https://www.twilio.com/docs/errors/{error.code})")
    finally:
        server.should_exit = True
        await serving


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Call a phone with a dummy conversation.")
    parser.add_argument("to", type=phoneNumber, help="the number to call, like +919876543210")
    parser.add_argument(
        "--url", type=publicHost, default=os.getenv("VOICE_PUBLIC_URL") or None, help="your tunnel's https:// address"
    )
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--checkin", action="store_true", help='ask the traveller "Are you okay?" instead')
    args = parser.parse_args()
    if not args.url:
        parser.error("give --url, or set VOICE_PUBLIC_URL in .env")
    if missing := [name for name in SECRETS if not os.getenv(name)]:
        parser.error(f"missing in .env: {', '.join(missing)}")
    try:
        asyncio.run(main(args.to, args.url, args.port, "checkin" if args.checkin else "contactAlert"))
    except KeyboardInterrupt:
        pass
