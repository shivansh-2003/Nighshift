"""The Twilio basics that phone.py and the dialer share: the TwiML, the audio stream's handshake, the limits."""

from __future__ import annotations

import argparse
import re
from urllib.parse import urlsplit

from fastapi import WebSocket
from pipecat.runner.utils import parse_telephony_websocket
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import Connect, VoiceResponse

from audio.settings.presets import PURPOSE_PRESETS

STREAM_PATH = "/ws/twilio"
RING_S = 30
ENDED = ("completed", "busy", "failed", "no-answer", "canceled")


def phoneNumber(text: str) -> str:
    number = re.sub(r"[\s()\-]", "", text)
    if not re.fullmatch(r"\+[1-9]\d{7,14}", number):
        raise argparse.ArgumentTypeError("write it with the country code, like +919876543210")
    return number


def publicHost(url: str) -> str:
    """ "https://x.ngrok-free.app/" -> "x.ngrok-free.app"."""
    parts = urlsplit(url if "://" in url else f"https://{url}")
    host = parts.hostname or ""
    if parts.scheme != "https" or "." not in host or host.startswith("127."):
        raise argparse.ArgumentTypeError("Twilio needs a public https:// address: run `ngrok http 7860` and use that")
    return parts.netloc


def timeLimit(purpose: str) -> int:
    """A minute past our own limit: stops a stuck call from running on."""
    return int(PURPOSE_PRESETS[purpose]["max_call_duration_s"]) + 60


def streamUrl(host: str) -> str:
    return f"wss://{host}{STREAM_PATH}"


def streamTwiml(host: str, **parameters: str) -> str:
    connect = Connect()
    stream = connect.stream(url=streamUrl(host))
    for name, value in parameters.items():
        stream.parameter(name=name, value=value)
    response = VoiceResponse()
    response.append(connect)
    return str(response)


async def openStream(websocket: WebSocket, host: str, authToken: str) -> tuple[str, dict[str, str]] | None:
    """Accept Twilio's audio stream: (call SID, our stream parameters), or None after refusing a stranger."""
    # Twilio signs the exact wss:// address from the TwiML; behind a tunnel, websocket.url is not that.
    signature = websocket.headers.get("x-twilio-signature", "")
    if not RequestValidator(authToken).validate(streamUrl(host), {}, signature):
        await websocket.close(1008)
        return None
    await websocket.accept()
    started = (await parse_telephony_websocket(websocket))[1]
    return started.get("call_id", ""), started.get("body") or {}
