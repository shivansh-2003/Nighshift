"""`Idempotency-Key` for the internal API's POSTs, as a route class.

The calling service sends `<call_sid>:<action>`. A repeat with the same key and body gets the stored
2xx response; the same key with a different body or endpoint is a 422; a repeat while the first is still
running is a 409. Only 2xx responses are stored, so a failed request can simply be retried.
"""

import hashlib
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute

from app.core.db import SessionLocal
from app.core.errors import Conflict, Invalid, problem_handler
from app.domain import idempotency

HEADER = "Idempotency-Key"


class IdempotentRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def withKey(request: Request) -> Response:
            key = request.headers.get(HEADER)
            if request.method != "POST" or not key:
                return await handler(request)
            body = await request.body()
            digest = hashlib.sha256(request.url.path.encode() + b"\n" + body).hexdigest()
            async with SessionLocal() as db, db.begin():
                state, row = await idempotency.claim(db, key, request.url.path, digest)
            if state == "replay" and row:
                return Response(
                    row.response,
                    row.status_code or 200,
                    media_type="application/json",
                    headers={"Idempotent-Replay": "true"},
                )
            if state == "mismatch":
                return await problem_handler(
                    request, Invalid(f"{HEADER} {key!r} was already used for a different request.")
                )
            if state == "running":
                return await problem_handler(
                    request, Conflict("The first request with this key is still running.")
                )
            try:
                response = await handler(request)
            except BaseException:
                async with SessionLocal() as db, db.begin():
                    await idempotency.release(db, key)
                raise
            async with SessionLocal() as db, db.begin():
                if 200 <= response.status_code < 300:
                    await idempotency.finish(db, key, response.status_code, bytes(response.body).decode())
                else:
                    await idempotency.release(db, key)
            return response

        return withKey
