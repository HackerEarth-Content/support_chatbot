"""Rejects oversized request bodies before they reach the app (413).

A declared Content-Length over the limit is refused without reading. A body without one
(chunked) is read here, up to the limit, and then handed to the app; reading it inside the app
would let FastAPI turn the error into a 400 after buffering more than we allow.
"""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int, max_message_bytes: int | None = None) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.max_message_bytes = max_message_bytes or max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        too_large = JSONResponse({"detail": "Request body too large"}, status_code=413)
        # Sending a message may carry a screenshot; every other body stays small.
        is_message = scope["method"] == "POST" and scope["path"].endswith("/messages")
        limit = self.max_message_bytes if is_message else self.max_bytes
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None:
            if not length.isdigit() or int(length) > limit:
                await too_large(scope, receive, send)
            else:
                await self.app(scope, receive, send)  # the server stops at Content-Length
            return

        body = b""
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return  # client went away
            body += message.get("body", b"")
            if len(body) > limit:
                await too_large(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        sent = False

        async def replay() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
