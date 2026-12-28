"""Abuse and cost protection for public endpoints that spend LLM tokens."""

import ipaddress
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

from app.config import get_settings
from app.llm.chat import usage_tracker


class RateLimiter:
    """Per-key sliding windows (minute and day), in memory.

    Enough for one server instance; several instances would need a shared store (Redis).
    """

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._last_sweep = time.monotonic()

    def _sweep(self, now: float) -> None:
        """Hourly, forget clients idle for a day so memory does not grow without bound."""
        if now - self._last_sweep < 3600:
            return
        self._last_sweep = now
        for key in [k for k, hits in self._hits.items() if not hits or now - hits[-1] > 86_400]:
            del self._hits[key]

    def check(self, key: str, per_minute: int, per_day: int) -> None:
        now = time.monotonic()
        self._sweep(now)
        hits = self._hits[key]
        while hits and now - hits[0] > 86_400:
            hits.popleft()
        last_minute = sum(1 for t in hits if now - t <= 60)
        if last_minute >= per_minute or len(hits) >= per_day:
            window = "minute" if last_minute >= per_minute else "day"
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"Rate limit reached ({per_minute}/minute, {per_day}/day). "
                f"Please try again in a {window}.",
            )
        hits.append(now)


chat_limiter = RateLimiter()


def client_ip(request: Request) -> str:
    """The rate-limit key for a caller: IPv4 address, or IPv6 /64 network."""
    address = request.headers.get(get_settings().client_ip_header, "").strip()
    if not address:
        address = request.client.host if request.client else "unknown"
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(parsed, ipaddress.IPv6Address):
        # One home connection owns a whole /64, so per-address limits mean nothing.
        return str(ipaddress.ip_network((parsed, 64), strict=False))
    return str(parsed)


def guard_chat(request: Request) -> None:
    settings = get_settings()
    usage_tracker.reset_if_new_day()
    spent = usage_tracker.total_cost()
    if spent >= settings.llm_budget_usd:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "The demo's daily LLM budget is used up. Please try again tomorrow.",
        )
    chat_limiter.check(client_ip(request), settings.chat_per_minute, settings.chat_per_day)
