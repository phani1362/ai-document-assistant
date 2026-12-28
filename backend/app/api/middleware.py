"""Request IDs, access logging, security headers, and a request body size cap.

Plain ASGI rather than BaseHTTPMiddleware, which buffers and would interfere with the
/chat event stream and its cancellation when a client disconnects.
"""

import logging
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("app.access")

# The largest valid /chat body (12 history messages of 4,000 characters, JSON-escaped)
# is about 300 KB.
MAX_BODY_BYTES = 512 * 1024

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex[:16]
        started = time.perf_counter()
        status = 500
        received = 0

        async def limited_receive() -> Message:
            # Counting bytes covers chunked uploads, which carry no Content-Length.
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_BODY_BYTES:
                    raise HTTPException(413, "Request body too large")
            return message

        async def send_with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        try:
            await self.app(scope, limited_receive, send_with_headers)
        finally:
            # Path only: no query strings, bodies, or IPs, so logs hold no user content.
            logger.info(
                "request_id=%s method=%s path=%s status=%s duration_ms=%.0f",
                request_id,
                scope["method"],
                scope["path"],
                status,
                (time.perf_counter() - started) * 1000,
            )
