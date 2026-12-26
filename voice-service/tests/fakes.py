"""Stand-ins for the web app and Twilio that keep the rules the dialer relies on."""

import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx

JOURNEY, CHECK_IN, TRAVELLER, CONTACT = "j1", "c1", "+12025550100", "+12025550101"
MISSED = ("no_answer", "unreachable", "failed", "uncertain")


class FakeWeb:
    """/internal/v1: one journey with one check-in, its claims, and idempotency keys."""

    def __init__(self, retries=0, journey="active", consent=None, phone=TRAVELLER):
        self.journey, self.checkIn, self.attempt, self.retries = journey, "pending", 0, retries
        self.consent, self.phone = consent, phone
        self.log, self.keys, self.down = [], {}, set()

    def names(self):
        return [entry[0] for entry in self.log]

    def kinds(self):
        return [body["kind"] for name, body in self.log if name == "events"]

    def handle(self, request):
        name = request.url.path.rsplit("/", 1)[-1]
        if name in self.down:
            return httpx.Response(503)
        if name == "call-context":
            return httpx.Response(200, json=self.context())
        if name == "due":
            due = [{"id": CHECK_IN, "journey_id": JOURNEY}] if self.checkIn == "pending" or self.retryDue() else []
            return httpx.Response(200, json=due)
        body, key = json.loads(request.content), request.headers.get("Idempotency-Key")
        if key in self.keys:
            return self.keys[key][1] if self.keys[key][0] == body else httpx.Response(422, text="different request")
        response = getattr(self, name)(body)
        if response.status_code < 300:
            self.log.append((name, body))
            if key:
                self.keys[key] = (body, response)
        return response

    def retryDue(self):
        return self.checkIn in MISSED and self.attempt < self.retries

    def claim(self, body):
        if self.journey != "active" or not (self.checkIn == "pending" or self.retryDue()):
            return httpx.Response(409, text="not claimable")
        self.attempt += self.retryDue()
        self.checkIn = "claimed"
        return httpx.Response(200, json={"attempt": self.attempt})

    def started(self, body):
        if self.checkIn not in ("claimed", "in_progress"):
            return httpx.Response(409, text="not claimed")
        self.checkIn = "in_progress"
        return httpx.Response(200, json={})

    def outcome(self, body):
        if self.checkIn not in ("claimed", "in_progress") or body["attempt"] != self.attempt:
            return httpx.Response(409, text="not claimed")
        self.checkIn = body["status"]
        return httpx.Response(200, json={})

    def escalate(self, body):
        if self.journey not in ("active", "escalated"):
            return httpx.Response(409, text="not active")
        self.journey = "escalated"
        return httpx.Response(200, json={})

    def events(self, body):
        return httpx.Response(201, json={})

    def context(self):
        now = datetime.now(UTC)
        person = {"name": "Asha Verma", "language": "en", "timezone": "Asia/Kolkata", "phone_e164": self.phone}
        contact = {"id": "p1", "name": "Priya Sharma", "phone_e164": CONTACT, "relationship": "sister"}
        return {
            "journey_id": JOURNEY,
            "status": self.journey,
            "traveller": person,
            "origin_label": "Office",
            "destination_label": "Home",
            "expected_arrival_at": (now + timedelta(hours=1)).isoformat(),
            "last_confirmed_checkin_at": None,
            "escalation_contact": {**contact, "consent_status": self.consent},
            "retry_policy": {"retry_attempts": self.retries, "retry_gap_min": 3},
            "travel_mode": "cab",
            "checkins": [{"id": CHECK_IN, "seq": 1, "due_at": now.isoformat(), "status": self.checkIn}],
            "recent_events": [],
        }


class FakeTwilio:
    """calls.create/list/fetch/update and messages.create, with a way to lose or refuse the next request."""

    def __init__(self):
        self.placed, self.texts, self.hungUp = [], [], []
        self.before, self.after = [], []  # exceptions to raise instead of placing, or once it was placed
        self.calls = FakeCalls(self)
        self.messages = SimpleNamespace(create=self.text)

    def text(self, **message):
        if self.before:
            raise self.before.pop(0)
        self.texts.append(message)
        return SimpleNamespace(sid=f"SM{len(self.texts)}")

    def to(self, number):
        return [call for call in self.placed if call.to == number]


class FakeCalls:
    def __init__(self, twilio):
        self.twilio = twilio

    def create(self, *, to, twiml, **options):
        if self.twilio.before:
            raise self.twilio.before.pop(0)
        dialId, token = re.findall(r'value="([^"]+)"', twiml)
        sid = f"CA{len(self.twilio.placed) + 1}"
        call = SimpleNamespace(
            sid=sid, to=to, dialId=dialId, token=token, status="queued", answered_by=None, options=options,
            date_created=datetime.now(UTC),
        )  # fmt: skip
        self.twilio.placed.append(call)
        if self.twilio.after:
            raise self.twilio.after.pop(0)
        return call

    def list(self, *, to, limit):
        return self.twilio.to(to)[::-1][:limit]

    def __call__(self, sid):
        call = next(c for c in self.twilio.placed if c.sid == sid)
        return SimpleNamespace(fetch=lambda: call, update=lambda status: self.twilio.hungUp.append(sid))
