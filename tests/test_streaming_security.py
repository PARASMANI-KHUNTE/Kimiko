"""Regression tests for streaming and rate-limit concurrency (issue #16)."""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from kimiko.api.deps import get_db_session, get_orchestrator
from kimiko.api.middleware import rate_limit as rate_limit_module
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import (
    RateLimitManager,
    rate_limit_middleware,
)
from kimiko.api.v1 import chat as chat_module


class FakeRedis:
    def __init__(self, result=1):
        self.calls: list[tuple] = []
        self.result = result

    async def eval(self, *args):
        self.calls.append(args)
        return self.result


@pytest.fixture()
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(rate_limit_module, "get_redis", lambda: fake)
    monkeypatch.setattr(
        rate_limit_module,
        "get_settings",
        lambda: SimpleNamespace(
            rate_limit_rpm=10,
            rate_limit_agent_steps_per_hour=20,
            rate_limit_max_tokens_per_request=100,
        ),
    )
    return fake


def test_sliding_window_uses_atomic_lua_and_unique_members(redis):
    asyncio.run(RateLimitManager.check_request_rate("client-1"))
    asyncio.run(RateLimitManager.check_request_rate("client-1"))

    assert len(redis.calls) == 2
    for script, keys, key, cutoff, now, member, limit, ttl in redis.calls:
        assert keys == 1
        assert key == "ratelimit:rpm:client-1"
        assert script == rate_limit_module._SLIDING_WINDOW_LUA
        assert "ZREMRANGEBYSCORE" in script
        assert "ZCARD" in script
        assert "ZADD" in script
        assert re.match(r"^[0-9.]+:[0-9a-f-]{36}$", member)
        assert float(cutoff) < float(now)
        assert int(limit) == 10
        assert int(ttl) == 61
    assert redis.calls[0][5] != redis.calls[1][5]


def test_rate_limit_rejects_when_lua_reports_limit(redis):
    redis.result = -1
    with pytest.raises(HTTPException) as exc:
        asyncio.run(RateLimitManager.check_request_rate("client-1"))
    assert exc.value.status_code == 429
    assert exc.value.headers["Retry-After"] == "60"


def test_agent_steps_check_does_not_record(redis):
    asyncio.run(RateLimitManager.check_agent_steps("client-1"))
    assert len(redis.calls) == 1
    assert "ZADD" not in rate_limit_module._COUNT_WINDOW_LUA


def test_record_agent_step_uses_unique_member_and_limit(redis):
    asyncio.run(RateLimitManager.record_agent_step("client-1"))
    assert len(redis.calls) == 1
    script, keys, key, cutoff, now, member, limit, ttl = redis.calls[0]
    assert keys == 1
    assert key == "ratelimit:agent_steps:client-1"
    assert script == rate_limit_module._RECORD_STEP_LUA
    assert "ZADD" in script
    assert float(cutoff) < float(now)
    assert re.match(r"^[0-9.]+:[0-9a-f-]{36}$", member)
    assert int(limit) == 20
    assert int(ttl) == 3601


def test_token_limit_wired(monkeypatch):
    settings = SimpleNamespace(rate_limit_max_tokens_per_request=10)
    monkeypatch.setattr(rate_limit_module, "get_settings", lambda: settings)
    RateLimitManager.check_token_limit(10)
    with pytest.raises(HTTPException) as exc:
        RateLimitManager.check_token_limit(11)
    assert exc.value.status_code == 413


def test_stream_cancels_watcher_on_normal_completion(monkeypatch):
    class FakeOrchestrator:
        async def process_stream(self, *args, **kwargs):
            yield {"data": '{"event":"token","data":"ok"}'}

    async def fake_db():
        yield None

    app = FastAPI()
    app.include_router(chat_module.router)
    app.dependency_overrides[get_orchestrator] = lambda: FakeOrchestrator()
    app.dependency_overrides[get_db_session] = fake_db
    app.dependency_overrides[verify_api_key] = lambda: {}
    app.dependency_overrides[rate_limit_middleware] = lambda: None

    seen = {}

    original_create_task = asyncio.create_task

    def tracked_create_task(coro, **kwargs):
        task = original_create_task(coro, **kwargs)
        seen["watcher"] = task
        return task

    monkeypatch.setattr(chat_module.asyncio, "create_task", tracked_create_task)

    with TestClient(app) as client:
        response = client.post(
            "/chat/stream",
            json={"message": "hello", "session_id": "s1"},
            headers={"Authorization": "Bearer test"},
        )
    assert response.status_code == 200
    assert '"event":"token"' in response.text
    assert seen["watcher"].done()
    assert seen["watcher"].cancelled()
    app.dependency_overrides.clear()


def test_stream_failure_also_cancels_watcher(monkeypatch):
    class FakeOrchestrator:
        async def process_stream(self, *args, **kwargs):
            raise RuntimeError("boom")
            yield  # pragma: no cover

    async def fake_db():
        yield None

    app = FastAPI()
    app.include_router(chat_module.router)
    app.dependency_overrides[get_orchestrator] = lambda: FakeOrchestrator()
    app.dependency_overrides[get_db_session] = fake_db
    app.dependency_overrides[verify_api_key] = lambda: {}
    app.dependency_overrides[rate_limit_middleware] = lambda: None

    seen = {}
    original_create_task = asyncio.create_task

    def tracked_create_task(coro, **kwargs):
        task = original_create_task(coro, **kwargs)
        seen["watcher"] = task
        return task

    monkeypatch.setattr(chat_module.asyncio, "create_task", tracked_create_task)

    with TestClient(app, raise_server_exceptions=False) as client:
        client.post(
            "/chat/stream",
            json={"message": "hello", "session_id": "s1"},
            headers={"Authorization": "Bearer test"},
        )
    assert seen["watcher"].done()
    assert seen["watcher"].cancelled()
    app.dependency_overrides.clear()
