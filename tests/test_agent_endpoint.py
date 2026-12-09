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

        async def stream(self, goal, history, images, max_steps):
            self.calls.append((goal, history, images, max_steps))
            yield {"event": "thought", "step": 1, "data": "thinking"}
            yield {"event": "tool_call", "step": 1, "tool": "terminal_run", "input": {"command": "dir"}}
            yield {"event": "observation", "step": 1, "tool": "terminal_run", "data": "ok"}
            yield {"event": "answer", "data": "streamed answer", "steps": ["Thought: thinking"]}
            yield {"event": "done"}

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
    app.dependency_overrides[verify_api_key] = lambda: {"user_id": "auth-user", "role": "admin"}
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


def test_agent_stream_emits_sse_events_and_persists_history(client):
    test_client, _orchestrator, saved, checked, recorded = client

    resp = test_client.post(
        "/agent/stream",
        json={"goal": "stream task", "session_id": "s-stream", "max_steps": 3},
        headers={"Authorization": "Bearer test"},
    )

    assert resp.status_code == 200
    assert '"event": "thought"' in resp.text
    assert '"event": "tool_call"' in resp.text
    assert '"event": "observation"' in resp.text
    assert '"event": "answer"' in resp.text
    assert '"data": "streamed answer"' in resp.text
    assert [m.role for m in saved] == [Role.USER, Role.ASSISTANT]
    assert saved[0].content == "stream task"
    assert saved[1].content == "streamed answer"
    assert len(checked) == 1
    assert len(recorded) == 1


def test_agent_approvals_proxy_strips_secret_and_forwards_decision(client, monkeypatch):
    test_client, *_ = client
    fake_settings = SimpleNamespace(
        os_bridge_url="http://bridge.local:8001",
        os_bridge_token="bridge-secret",
        default_model="qwen3.5:4b",
    )
    monkeypatch.setattr(agent_routes, "get_settings", lambda: fake_settings)
    monkeypatch.setattr("kimiko.config.get_settings", lambda: fake_settings)

    calls = []

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            calls.append(("GET", url, headers))
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "pending": {
                        "id": "act-1",
                        "type": "terminal",
                        "command": "git status",
                        "confirm_token": "super-secret-token",
                        "status": "pending",
                    }
                },
            )

        async def post(self, url, json=None, headers=None):
            calls.append(("POST", url, json, headers))
            return SimpleNamespace(status_code=200, json=lambda: {"success": True})

    monkeypatch.setattr(agent_routes.httpx, "AsyncClient", FakeAsyncClient)

    pending_resp = test_client.get(
        "/agent/approvals/pending",
        headers={"Authorization": "Bearer test"},
    )
    assert pending_resp.status_code == 200
    pending_data = pending_resp.json()
    assert pending_data["bridge_available"] is True
    assert pending_data["pending"]["id"] == "act-1"
    assert "confirm_token" not in pending_data["pending"]

    bad_confirm = test_client.post(
        "/agent/approvals/confirm",
        json={"action_id": "wrong-id"},
        headers={"Authorization": "Bearer test"},
    )
    assert bad_confirm.status_code == 404

    ok_confirm = test_client.post(
        "/agent/approvals/confirm",
        json={"action_id": "act-1"},
        headers={"Authorization": "Bearer test"},
    )
    assert ok_confirm.status_code == 200
    assert ok_confirm.json() == {"success": True}
    post_calls = [c for c in calls if c[0] == "POST"]
    assert post_calls[0][1] == "http://bridge.local:8001/approval/confirm"
    assert post_calls[0][2] == {"confirm_token": "super-secret-token"}
    assert post_calls[0][3] == {"X-Kimiko-Bridge-Token": "bridge-secret"}


@pytest.mark.asyncio()
async def test_terminal_tool_sends_bridge_token_and_handles_denial(monkeypatch):
    from kimiko.tools import os_bridge, terminal

    fake_settings = SimpleNamespace(
        os_bridge_url="http://bridge.local:8001",
        os_bridge_token="bridge-secret",
    )
    monkeypatch.setattr("kimiko.config.get_settings", lambda: fake_settings)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(os_bridge.asyncio, "sleep", no_sleep)

    captured_headers = []

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            captured_headers.append(headers)
            return SimpleNamespace(status_code=200, json=lambda: {"action_id": "act-9"})

        async def get(self, url, headers=None):
            captured_headers.append(headers)
            if url.endswith("/approval/pending"):
                return SimpleNamespace(status_code=200, json=lambda: {"pending": None})
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"denied": True, "success": False},
            )

    monkeypatch.setattr(terminal.httpx, "AsyncClient", FakeClient)

    tool = terminal.TerminalTool()
    output = await tool.run(command="echo hi")
    assert "denied by the user" in output
    assert all(h == {"X-Kimiko-Bridge-Token": "bridge-secret"} for h in captured_headers)
