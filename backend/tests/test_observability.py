"""Observability regressions for route cardinality and Redis session expiry (#56)."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Never
from unittest.mock import AsyncMock

import fakeredis
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import Counter, Gauge, Histogram
from redis.exceptions import ConnectionError

from kimiko.api.middleware import logging as logging_module
from kimiko.api.middleware.logging import LoggingMiddleware
from kimiko.memory import short_term as short_term_module
from kimiko.memory.short_term import ShortTermMemory
from kimiko.models.schemas import Message, Role


def test_http_metrics_use_route_templates_and_record_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = Counter(
        "test_requests", "requests", ["method", "endpoint", "status_code"], registry=None
    )
    duration = Histogram(
        "test_duration", "duration", ["method", "endpoint", "status_code"], registry=None
    )
    monkeypatch.setattr(logging_module, "HTTP_REQUESTS_TOTAL", requests)
    monkeypatch.setattr(logging_module, "HTTP_REQUEST_DURATION", duration)

    app = FastAPI()
    app.add_middleware(LoggingMiddleware)

    @app.get("/items/{item_id}")
    async def item(item_id: str) -> dict[str, str]:
        return {"id": item_id}

    @app.get("/fail/{item_id}")
    async def fail(item_id: str) -> None:
        raise ValueError(item_id)

    with TestClient(app, raise_server_exceptions=False) as client:
        for index in range(5):
            response = client.get(f"/items/{index}")
            assert response.status_code == 200
            assert response.headers["X-Request-ID"]
            assert client.get(f"/missing/{index}").status_code == 404
        assert client.get("/fail/unique-id").status_code == 500

    assert requests.labels("GET", "/items/{item_id}", "200")._value.get() == 5
    assert requests.labels("GET", "unmatched", "404")._value.get() == 5
    assert requests.labels("GET", "/fail/{item_id}", "500")._value.get() == 1
    endpoints = {
        sample.labels["endpoint"] for metric in requests.collect() for sample in metric.samples
    }
    assert endpoints == {"/items/{item_id}", "/fail/{item_id}", "unmatched"}
    assert duration.labels("GET", "/fail/{item_id}", "500")._sum.get() > 0


@pytest.mark.asyncio()
async def test_session_gauge_tracks_expiry_recreation_and_repeated_clear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    gauge = Gauge("test_active_sessions", "sessions", registry=None)
    monkeypatch.setattr(short_term_module, "get_redis", lambda: redis)
    monkeypatch.setattr(short_term_module, "ACTIVE_SESSIONS", gauge)
    monkeypatch.setattr(
        short_term_module, "get_settings", lambda: SimpleNamespace(session_ttl_seconds=1)
    )
    memory = ShortTermMemory()
    message = Message(role=Role.USER, content="hello")
    try:
        assert await memory.add_message("one", message) == 1
        assert await memory.add_message("one", message) == 2
        # A session that predates this process must also count; summary-only and
        # unrelated keys must not count as active conversations.
        await redis.rpush("session:existing:messages", "old message")
        await redis.set("session:one:summary", "retained summary")
        await redis.set("session:wrong-type:messages", "not a conversation")
        await redis.rpush("other:list", "not a session")
        await memory.refresh_active_session_count()
        assert gauge._value.get() == 2

        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + 2)
        await memory.refresh_active_session_count()
        assert gauge._value.get() == 1
        assert not await redis.exists("session:one:messages")
        await memory.clear_session("one")
        await memory.clear_session("one")
        await memory.refresh_active_session_count()
        assert gauge._value.get() == 1

        assert await memory.add_message("one", message) == 1
        await memory.refresh_active_session_count()
        assert gauge._value.get() == 2
        await memory.clear_session("one")
        await memory.clear_session("existing")
        await memory.refresh_active_session_count()
        assert gauge._value.get() == 0
    finally:
        await redis.aclose()


@pytest.mark.asyncio()
async def test_session_count_deduplicates_scan_and_rechecks_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    gauge = Gauge("test_scan_sessions", "sessions", registry=None)
    await redis.rpush("session:live:messages", "message")
    await redis.rpush("session:expired:messages", "message")

    async def scan_iter(**kwargs: object) -> AsyncIterator[str]:
        assert kwargs == {"match": "session:*:messages", "count": 1000, "_type": "list"}
        yield "session:live:messages"
        yield "session:live:messages"
        yield "session:expired:messages"
        await redis.delete("session:expired:messages")

    monkeypatch.setattr(redis, "scan_iter", scan_iter)
    monkeypatch.setattr(short_term_module, "get_redis", lambda: redis)
    monkeypatch.setattr(short_term_module, "ACTIVE_SESSIONS", gauge)
    try:
        await ShortTermMemory().refresh_active_session_count()
        assert gauge._value.get() == 1
    finally:
        await redis.aclose()


@pytest.mark.asyncio()
@pytest.mark.parametrize("uninitialized", [True, False])
async def test_redis_outage_does_not_publish_a_stale_session_count(
    monkeypatch: pytest.MonkeyPatch,
    uninitialized: bool,
) -> None:
    gauge = Gauge("test_unavailable_sessions", "sessions", registry=None)
    gauge.set(12)
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    await redis.rpush("session:live:messages", "message")

    def unavailable() -> Never:
        raise RuntimeError("not initialized")

    if uninitialized:
        monkeypatch.setattr(short_term_module, "get_redis", unavailable)
    else:
        monkeypatch.setattr(short_term_module, "get_redis", lambda: redis)
        monkeypatch.setattr(redis, "exists", AsyncMock(side_effect=ConnectionError("offline")))
    monkeypatch.setattr(short_term_module, "ACTIVE_SESSIONS", gauge)
    try:
        await ShortTermMemory().refresh_active_session_count()
        assert math.isnan(gauge._value.get())
        # A later successful scrape must replace the unavailable observation.
        monkeypatch.setattr(short_term_module, "get_redis", lambda: redis)
        monkeypatch.setattr(redis, "exists", AsyncMock(return_value=1))
        await ShortTermMemory().refresh_active_session_count()
        assert gauge._value.get() == 1
    finally:
        await redis.aclose()


@pytest.mark.asyncio()
async def test_session_refresh_has_bounded_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    gauge = Gauge("test_slow_sessions", "sessions", registry=None)
    closed = asyncio.Event()

    async def blocked_scan(**kwargs: object) -> AsyncIterator[str]:
        try:
            yield "session:one:messages"
            await asyncio.Event().wait()
        finally:
            closed.set()

    monkeypatch.setattr(
        short_term_module, "get_redis", lambda: SimpleNamespace(scan_iter=blocked_scan)
    )
    monkeypatch.setattr(short_term_module, "ACTIVE_SESSIONS", gauge)
    monkeypatch.setattr(short_term_module, "_SESSION_METRICS_TIMEOUT_SECONDS", 0.01)
    await ShortTermMemory().refresh_active_session_count()
    assert math.isnan(gauge._value.get())
    assert closed.is_set()
