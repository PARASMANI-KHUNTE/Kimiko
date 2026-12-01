"""Regression tests for agent endpoint state and history (issue #15)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from kimiko.api.deps import get_orchestrator
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import (
    RateLimitManager,
    rate_limit_middleware,
)
from kimiko.api.v1 import agent as agent_routes
from kimiko.models.schemas import Message, Role


@pytest.fixture()
def client(monkeypatch):
    saved: list[Message] = []

    async def add_message(session_id, message, **kwargs):
        saved.append(message)

    async def get_conversation(session_id):
        return list(saved)

    class FakeAgentEngine:
        def __init__(self):
            self.max_steps = 5
            self.calls = []

        async def run(self, goal, history, images, max_steps):
            self.calls.append((goal, history, images, max_steps))
            return "answer", ["step"]

    async def schedule(_model):
        return None

    orchestrator = SimpleNamespace(
        agent_engine=FakeAgentEngine(),
        memory=SimpleNamespace(
            add_message=add_message,
            get_conversation=get_conversation,
        ),
        scheduler=SimpleNamespace(schedule_chat=schedule, schedule_vision=schedule),
    )
    recorded = []
    checked = []

    async def record(client_id):
        recorded.append(client_id)

    async def check(client_id):
        checked.append(client_id)

    monkeypatch.setattr(RateLimitManager, "record_agent_step", record)
    monkeypatch.setattr(RateLimitManager, "check_agent_steps", check)

    app = FastAPI()
    app.include_router(agent_routes.router)
    app.dependency_overrides[get_orchestrator] = lambda: orchestrator
    app.dependency_overrides[verify_api_key] = lambda: {"user_id": "auth-user"}
    app.dependency_overrides[rate_limit_middleware] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, orchestrator, saved, checked, recorded
    app.dependency_overrides.clear()


def test_agent_run_is_per_request_and_persists_history(client):
    test_client, orchestrator, saved, checked, recorded = client

    first = test_client.post(
        "/agent/run",
        json={"goal": "first task", "session_id": "s1", "max_steps": 2},
        headers={"Authorization": "Bearer test"},
    )
    second = test_client.post(
        "/agent/run",
        json={"goal": "second task", "session_id": "s1", "max_steps": 8},
        headers={"Authorization": "Bearer test"},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert [call[3] for call in orchestrator.agent_engine.calls] == [2, 8]
    assert orchestrator.agent_engine.max_steps == 5

    assert [message.role for message in saved] == [
        Role.USER,
        Role.ASSISTANT,
        Role.USER,
        Role.ASSISTANT,
    ]
    assert saved[0].content == "first task"
    assert saved[1].content == "answer"
    assert [m.content for m in orchestrator.agent_engine.calls[1][1]] == [
        "first task",
        "answer",
    ]
    assert all(
        isinstance(m, AIMessage) or hasattr(m, "content")
        for m in orchestrator.agent_engine.calls[1][1]
    )
    assert len(checked) == 2
    assert len(recorded) == 2
