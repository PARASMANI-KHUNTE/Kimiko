"""Regression tests for API key validation (issue #7)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from kimiko.api.middleware import auth
from kimiko.config import Environment, get_settings


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.expirations = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, ex=None):
        self.values[key] = value
        self.expirations[key] = ex


def credentials(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


@pytest.fixture()
def auth_env(monkeypatch):
    redis = FakeRedis()
    settings = SimpleNamespace(
        is_development=False,
        api_secret_key="sharedprefix-master-key",
    )
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "get_redis", lambda: redis)

    @asynccontextmanager
    async def no_database():
        raise RuntimeError("database not initialized")
        yield  # pragma: no cover

    monkeypatch.setattr(auth, "session_scope", no_database)
    return redis


def test_production_rejects_the_default_master_key(monkeypatch):
    monkeypatch.setenv("KIMIKO_ENV", Environment.PRODUCTION.value)
    monkeypatch.setenv("KIMIKO_API_SECRET_KEY", "change-me-in-production")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValidationError, match="unique non-empty value"):
            get_settings()
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio()
async def test_cache_uses_full_token_hash_not_prefix(auth_env):
    master = "sharedprefix-master-key"
    attacker = "sharedprefix-attacker-token"

    user_info = await auth.verify_api_key(credentials(master))
    assert user_info == {"user_id": "admin", "role": "admin"}

    assert auth_env.values[auth._cache_key_for(master)]
    assert auth._cache_key_for(master) != auth._cache_key_for(attacker)
    assert auth._cache_key_for(attacker) not in auth_env.values
    assert auth_env.expirations[auth._cache_key_for(master)] == auth.KEY_CACHE_TTL

    # Sharing the first 16 characters must not grant access.
    with pytest.raises(HTTPException) as exc:
        await auth.verify_api_key(credentials(attacker))
    assert exc.value.status_code == 401


@pytest.mark.asyncio()
async def test_database_backed_keys_are_verified(monkeypatch, auth_env):
    row = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        role="user",
        key_hash=auth.hash_api_key("database-key"),
        key_lookup_hash=None,
        last_used_at=None,
        is_active=True,
    )

    class FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return self

        def all(self):
            return self._rows

    class FakeSession:
        def __init__(self):
            self.calls = 0

        async def execute(self, statement):
            self.calls += 1
            # First query is indexed lookup (empty for legacy row); second is legacy fallback.
            return FakeResult([] if self.calls == 1 else [row])

    @asynccontextmanager
    async def fake_session_scope():
        yield FakeSession()

    monkeypatch.setattr(auth, "session_scope", fake_session_scope)

    user_info = await auth.verify_api_key(credentials("database-key"))
    assert user_info == {
        "user_id": str(row.user_id),
        "role": "user",
        "key_id": str(row.id),
    }
    assert row.last_used_at is not None
    assert row.key_lookup_hash == auth.lookup_hash_for("database-key")
    assert auth_env.values[auth._cache_key_for("database-key")]

    with pytest.raises(HTTPException):
        await auth.verify_api_key(credentials("wrong-key"))


@pytest.mark.asyncio()
async def test_indexed_key_lookup_skips_legacy_scan_and_uses_to_thread(monkeypatch, auth_env):
    row = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        role="admin",
        key_hash=auth.hash_api_key("indexed-key"),
        key_lookup_hash=auth.lookup_hash_for("indexed-key"),
        last_used_at=None,
        is_active=True,
    )
    queries = []

    class FakeResult:
        def scalars(self):
            return self

        def all(self):
            return [row]

    class FakeSession:
        async def execute(self, statement):
            queries.append(statement)
            return FakeResult()

    @asynccontextmanager
    async def fake_session_scope():
        yield FakeSession()

    monkeypatch.setattr(auth, "session_scope", fake_session_scope)

    to_thread_calls = []
    orig_to_thread = auth.asyncio.to_thread

    async def tracked_to_thread(fn, *args, **kwargs):
        to_thread_calls.append(fn)
        return await orig_to_thread(fn, *args, **kwargs)

    monkeypatch.setattr(auth.asyncio, "to_thread", tracked_to_thread)

    user_info = await auth.verify_api_key(credentials("indexed-key"))
    assert user_info["role"] == "admin"
    assert len(queries) == 1
    assert to_thread_calls == [auth.verify_key_hash]
    assert row.last_used_at is not None


@pytest.mark.asyncio()
async def test_cached_result_is_reused_without_database(monkeypatch, auth_env):
    token = "sharedprefix-master-key"
    await auth.verify_api_key(credentials(token))

    async def broken_session_scope():
        raise AssertionError("cache hit should not query the database")

    monkeypatch.setattr(auth, "session_scope", broken_session_scope)
    user_info = await auth.verify_api_key(credentials(token))
    assert user_info["role"] == "admin"
