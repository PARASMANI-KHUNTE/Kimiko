"""Tests for tenant isolation and admin role enforcement (issue #45)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.deps import get_db_session, get_orchestrator
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.api.v1 import agent as agent_routes
from kimiko.api.v1 import chat as chat_routes
from kimiko.api.v1 import documents as doc_routes
from kimiko.api.v1 import memory as memory_routes
from kimiko.api.v1 import plugins as plugin_routes

USER_A = str(uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"))
USER_B = str(uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"))


def _build_app(auth_payload: dict) -> TestClient:
    app = FastAPI()
    app.include_router(agent_routes.router)
    app.include_router(chat_routes.router)
    app.include_router(doc_routes.router)
    app.include_router(memory_routes.router)
    app.include_router(plugin_routes.router)

    async def fake_db():
        yield None

    async def fake_search(**kwargs):
        return []

    async def fake_list_docs(user_id):
        return []

    async def fake_get_by_id(db, memory_id):
        return SimpleNamespace(id=memory_id, user_id=USER_B)

    async def fake_delete_memory(db, memory_id):
        return True

    orchestrator = SimpleNamespace(
        memory=SimpleNamespace(
            search=fake_search,
            long_term=SimpleNamespace(get_by_id=fake_get_by_id),
            delete_memory=fake_delete_memory,
        ),
        document_engine=SimpleNamespace(list_documents=fake_list_docs),
        plugin_manager=SimpleNamespace(
            reload_plugins=lambda: [],
            toggle_plugin=lambda name, enabled=None: {"name": name, "enabled": True},
        ),
    )

    app.dependency_overrides[verify_api_key] = lambda: auth_payload
    app.dependency_overrides[rate_limit_middleware] = lambda: None
    app.dependency_overrides[get_db_session] = fake_db
    app.dependency_overrides[get_orchestrator] = lambda: orchestrator
    return TestClient(app)


def test_non_admin_is_blocked_from_admin_endpoints():
    client = _build_app({"user_id": USER_A, "role": "user"})
    assert client.get("/agent/approvals/pending").status_code == 403
    assert client.post("/agent/approvals/confirm", json={"action_id": "a1"}).status_code == 403
    assert client.post("/agent/approvals/deny", json={"action_id": "a1"}).status_code == 403
    assert client.post("/plugins/reload").status_code == 403
    assert client.post("/plugins/demo/toggle", json={"enabled": False}).status_code == 403


def test_user_role_cannot_access_other_tenant_resources(monkeypatch):
    client = _build_app({"user_id": USER_A, "role": "user"})

    # Cross-tenant memory search & create
    assert (
        client.post(
            "/memory/search",
            json={"user_id": USER_B, "query": "secret", "top_k": 5},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/memory",
            json={"user_id": USER_B, "text": "note"},
        ).status_code
        == 403
    )
    # Own memory search succeeds
    assert (
        client.post(
            "/memory/search",
            json={"user_id": USER_A, "query": "hello", "top_k": 5},
        ).status_code
        == 200
    )

    # Cross-tenant memory delete
    assert client.delete("/memory/mem-owned-by-b").status_code == 403

    # Cross-tenant document list & upload
    assert client.get(f"/documents?user_id={USER_B}").status_code == 403
    assert client.get(f"/documents?user_id={USER_A}").status_code == 200

    # Cross-tenant chat history
    class FakeStm:
        async def get_session_owner(self, session_id):
            return USER_B

        async def get_messages(self, session_id):
            return []

    monkeypatch.setattr(chat_routes, "ShortTermMemory", FakeStm)
    assert client.get("/chat/history/sess-b").status_code == 403

    # Missing session owner must also be rejected for non-admin callers
    class MissingOwnerStm:
        async def get_session_owner(self, session_id):
            return None

        async def get_messages(self, session_id):
            return []

    monkeypatch.setattr(chat_routes, "ShortTermMemory", MissingOwnerStm)
    assert client.get("/chat/history/sess-unknown").status_code == 403

    # Non-admin blocked from global tool activity & cross-tenant agent run
    assert client.get("/agent/activity").status_code == 403
    assert (
        client.post(
            "/agent/run",
            json={"goal": "hello world", "user_id": USER_B},
        ).status_code
        == 403
    )
