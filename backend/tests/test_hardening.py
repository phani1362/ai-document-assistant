"""Production safeguards: spend cap, rate-limit identity, timeouts, request limits."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import openai
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from starlette.requests import Request

from app.api import chat, limits
from app.api.middleware import MAX_BODY_BYTES
from app.config import get_settings
from app.db.session import get_sessionmaker
from app.llm.chat import PRICES, OpenAILLM, UsageTracker, is_reasoning_model
from app.llm.usage_store import sync_usage


def _request(peer: str = "10.0.0.1", **headers: str) -> Request:
    raw = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": (peer, 1234)})


@pytest.fixture
async def clean_usage() -> AsyncIterator[None]:
    async def truncate() -> None:
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(text("TRUNCATE llm_usage"))

    await truncate()
    yield
    await truncate()


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "chat_limiter", limits.RateLimiter())


def test_forged_forwarded_header_does_not_change_client_identity() -> None:
    real = _request(cf_connecting_ip="198.51.100.7")
    forged = _request(cf_connecting_ip="198.51.100.7", x_forwarded_for="203.0.113.9")

    assert limits.client_ip(real) == limits.client_ip(forged) == "198.51.100.7"
    assert limits.client_ip(_request(x_forwarded_for="203.0.113.9")) == "10.0.0.1"


def test_ipv6_clients_are_limited_per_network() -> None:
    first = limits.client_ip(_request(cf_connecting_ip="2001:db8:1:2::1"))
    second = limits.client_ip(_request(cf_connecting_ip="2001:db8:1:2:ffff::9"))

    assert first == second == "2001:db8:1:2::/64"


def test_rate_limiter_forgets_idle_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1_000_000.0
    monkeypatch.setattr(limits.time, "monotonic", lambda: now)
    limiter = limits.RateLimiter()
    limiter.check("old", 5, 5)
    now += 90_000
    limiter.check("new", 5, 5)

    assert set(limiter._hits) == {"new"}


def test_unlisted_model_still_counts_towards_the_budget() -> None:
    tracker = UsageTracker()
    tracker.record("some-future-model", 1_000_000, 0)

    assert tracker.total_cost() > 0


def test_configured_models_have_listed_prices() -> None:
    settings = get_settings()

    assert {settings.chat_model, settings.fast_model, settings.openai_embedding_model} <= set(
        PRICES
    )


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("gpt-6-luna", True),
        ("gpt-5.6-luna", True),
        ("gpt-10", True),
        ("o3-mini", True),
        ("gpt-4.1-mini", False),
        ("gpt-4o-mini", False),
    ],
)
def test_reasoning_models_get_effort_instead_of_temperature(model: str, expected: bool) -> None:
    llm = OpenAILLM(openai.AsyncOpenAI(api_key="test"), model, 60)

    assert is_reasoning_model(model) is expected
    assert (llm._temperature is openai.omit) is expected
    assert (llm._effort is openai.omit) is not expected


@pytest.mark.usefixtures("clean_usage")
async def test_spend_survives_a_restart_and_adds_up_across_instances() -> None:
    first, second = UsageTracker(), UsageTracker()
    first.record("gpt-6-luna", 1000, 100)
    second.record("gpt-6-luna", 500, 50)
    await sync_usage(first)
    await sync_usage(second)
    await sync_usage(second)  # nothing pending: must not double count

    restarted = UsageTracker()
    await sync_usage(restarted)

    usage = restarted.by_model["gpt-6-luna"]
    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (2, 1500, 150)
    assert second.total_cost() == restarted.total_cost()


@pytest.mark.usefixtures("clean_usage")
async def test_yesterdays_spend_does_not_count_today() -> None:
    tracker = UsageTracker()
    tracker.day -= timedelta(days=1)
    tracker.record("gpt-6-luna", 1_000_000, 0)
    await sync_usage(tracker)

    assert tracker.total_cost() == 0


async def test_failed_usage_sync_keeps_the_usage_for_later(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> Any:
        raise ConnectionError("database down")

    monkeypatch.setattr("app.llm.usage_store.get_sessionmaker", broken)
    tracker = UsageTracker()
    tracker.record("gpt-6-luna", 10, 1)
    await sync_usage(tracker)

    assert tracker.total_cost() >= 0
    assert sum(usage.calls for usage in tracker.take_pending().values()) == 1


@pytest.mark.usefixtures("clean_usage")
async def test_slow_answers_hit_the_deadline(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stuck(*_: object) -> AsyncIterator[dict[str, str]]:
        yield {"agent": "router", "detail": "Route: research"}
        await asyncio.sleep(30)

    monkeypatch.setattr(chat, "get_agent_graph", lambda: None)
    monkeypatch.setattr(chat, "stream_agents", stuck)
    monkeypatch.setattr(get_settings(), "answer_timeout_seconds", 0.05)

    streamed = await client.post("/chat", json={"question": "hi"})
    plain = await client.post("/ask", json={"question": "hi"})

    assert "event: step" in streamed.text
    assert "took too long" in streamed.text
    assert plain.status_code == 503
    assert "took too long" in plain.json()["detail"]


async def test_oversized_body_is_rejected(client: AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:  # chunked upload: no Content-Length
        for _ in range(MAX_BODY_BYTES // 65_536 + 1):
            yield b"x" * 65_536

    response = await client.post(
        "/ask", content=chunks(), headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 413


async def test_responses_carry_request_id_and_security_headers(client: AsyncClient) -> None:
    first, second = await client.get("/ping"), await client.get("/ping")

    assert first.headers["x-request-id"] != second.headers["x-request-id"]
    assert first.headers["x-content-type-options"] == "nosniff"
