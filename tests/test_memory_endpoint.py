"""Tests for memory search and CRUD endpoints (issue #18)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.deps import get_db_session, get_orchestrator
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.v1 import memory as memory_routes
from kimiko.db.bootstrap import DEFAULT_USER_ID


@pytest.fixture()
def memory_client():
    calls: dict[str, list] = {"search": [], "store": [], "delete": []}

    async def search(query, user_id=None, top_k=5, request_id=None):
        calls["search"].append((query, user_id, top_k))
        return [
            {
                "text": "Kimiko uses Qdrant",
                "score": 0.91,
                "point_id": "pt-1",
                "metadata": {"type": "document", "source": "arch.md"},
            }
        ]

    async def store_memory(**kwargs):
        calls["store"].append(kwargs)
        return "mem-123"

    async def delete_memory(db, memory_id):
        calls["delete"].append(memory_id)
        return memory_id == "mem-123"

    async def fake_db():
        yield None

    app = FastAPI()
    app.include_router(memory_routes.router)
    app.dependency_overrides[verify_api_key] = lambda: {"user_id": "default"}
    app.dependency_overrides[get_db_session] = fake_db
    app.dependency_overrides[get_orchestrator] = lambda: SimpleNamespace(
        memory=SimpleNamespace(
            search=search,
            store_memory=store_memory,
            delete_memory=delete_memory,
        )
    )

    with TestClient(app) as client:
        yield client, calls
    app.dependency_overrides.clear()


def test_memory_search_resolves_default_user_and_returns_source(memory_client):
    client, calls = memory_client
    resp = client.post(
        "/memory/search",
        json={"user_id": "default", "query": "vector db", "top_k": 5},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["source"] == "semantic"
    assert data[0]["score"] == 0.91
    assert calls["search"][0][1] == str(DEFAULT_USER_ID)


def test_memory_create_and_delete(memory_client):
    client, _calls = memory_client
    created = client.post(
        "/memory",
        json={
            "user_id": "default",
            "text": "Prefer concise answers",
            "tags": ["style"],
            "memory_type": "preference",
            "importance": 0.8,
        },
    )
    assert created.status_code == 201
    assert created.json()["id"] == "mem-123"

    deleted = client.delete("/memory/mem-123")
    assert deleted.status_code == 204

    missing = client.delete("/memory/nonexistent")
    assert missing.status_code == 404
