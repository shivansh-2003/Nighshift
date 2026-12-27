"""The phone line: who may open the audio stream, and how a call is dialled and followed to its end."""

import argparse
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pytest.importorskip("pipecat")
pytest.importorskip("twilio")

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402
from twilio.request_validator import RequestValidator  # noqa: E402

import phone  # noqa: E402
from call import CheckInCall, ContactCall  # noqa: E402
from dummy import SCENARIOS  # noqa: E402

HOST = "x.ngrok-free.app"


def makeLine():
    calls = []

    async def converse(websocket, callSid):
        calls.append(callSid)
        await websocket.close()

    return phone.PhoneLine(HOST, "secret", converse), calls


def connect(line, token, signedWith="secret"):
    signature = RequestValidator(signedWith).compute_signature(f"wss://{HOST}/ws/twilio", {})
    with TestClient(line.app).websocket_connect("/ws/twilio", headers={"X-Twilio-Signature": signature}) as ws:
        ws.send_json({"event": "connected", "protocol": "Call", "version": "1.0.0"})
        start = {"streamSid": "MZ1", "callSid": "CA1", "customParameters": {"token": token}}
        ws.send_json({"event": "start", "streamSid": "MZ1", "start": start})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()


def testOurOwnCallGetsThroughOnce():
    line, calls = makeLine()
    token = line.token
    assert f'<Parameter name="token" value="{token}"' in line.twiml()
    connect(line, token)
    connect(line, token)  # replayed
    assert calls == ["CA1"] and line.finished.is_set()


def testWrongTokenOrSignatureIsRefused():
    line, calls = makeLine()
    connect(line, "guess")
    with pytest.raises(WebSocketDisconnect):
        connect(line, line.token, signedWith="other")
    assert calls == [] and line.token


class FakeTwilio:
    def __init__(self, *statuses):
        self.statuses, self.created, self.updates = list(statuses), None, []
        self.calls = self

    def __call__(self, sid):
        return self

    def create(self, **kwargs):
        self.created = kwargs
        return SimpleNamespace(sid="CA1")

    def fetch(self):
        return SimpleNamespace(status=self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0])

    def update(self, **kwargs):
        self.updates.append(kwargs)


def dial(monkeypatch, twilio, stopping=lambda: False):
    async def noWait(seconds):
        pass

    monkeypatch.setenv("TWILIO_FROM_NUMBER", "+12025550199")
    monkeypatch.setattr(phone.asyncio, "sleep", noWait)
    return asyncio.run(phone.callPhone(twilio, makeLine()[0], "+12025550101", stopping, "checkin"))


def testUnansweredCallIsFollowedToItsEnd(monkeypatch):
    twilio = FakeTwilio("queued", "ringing", "no-answer")
    assert dial(monkeypatch, twilio) == "no-answer"
    assert twilio.created["to"] == "+12025550101" and "url" not in twilio.created
    assert twilio.updates == [] and twilio.created["time_limit"] == phone.timeLimit("checkin")


@pytest.mark.parametrize("name, kind", [("checkin", CheckInCall), ("contactAlert", ContactCall)])
def testTheScenarioDecidesWhichConversationIsHeld(monkeypatch, name, kind):
    for key in ("OPENAI_API_KEY", "ASSEMBLYAI_API_KEY"):
        monkeypatch.setenv(key, "x")
    assert type(phone.dummyCall(SCENARIOS[name], "CA1", None, transport="twilio")) is kind


def testStoppingTheScriptHangsUp(monkeypatch):
    twilio = FakeTwilio("in-progress")
    dial(monkeypatch, twilio, stopping=lambda: True)
    assert twilio.updates == [{"status": "completed"}]


def testNumbersAndAddresses():
    assert phone.phoneNumber("+91 98765-43210") == "+919876543210"
    assert phone.publicHost("https://x.ngrok-free.app/") == phone.publicHost("x.ngrok-free.app") == HOST
    for check, bad in [
        (phone.phoneNumber, "9876543210"),
        (phone.phoneNumber, "112"),
        (phone.publicHost, "http://localhost:7860"),
        (phone.publicHost, "https://127.0.0.1"),
    ]:
        with pytest.raises(argparse.ArgumentTypeError):
            check(bad)
