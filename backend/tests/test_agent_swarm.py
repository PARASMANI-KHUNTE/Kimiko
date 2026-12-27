"""Unit tests for AgentContextManager, ScopedToolRegistry, and SwarmOrchestrator."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage

from kimiko.agents import swarm as swarm_module
from kimiko.agents.context import AgentContextManager, SharedContext
from kimiko.agents.roles import ScopedToolRegistry, get_role_spec
from kimiko.agents.swarm import SwarmOrchestrator, _topological_waves, normalize_plan
from kimiko.api.deps import get_orchestrator
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import RateLimitManager, rate_limit_middleware
from kimiko.api.v1 import agent as agent_routes
from kimiko.tools.base import BaseTool
from kimiko.tools.registry import ToolRegistry


class _StubTool(BaseTool):
    def __init__(self, name: str, capabilities: list[str]) -> None:
        super().__init__(name=name, description=f"stub {name}", capabilities=capabilities)

    @property
    def args_schema(self):
        return None

    async def run(self, **kwargs):
        return f"ran:{self.name}"


def test_context_manager_compacts_history_and_truncates_observation():
    cm = AgentContextManager(max_history_tokens=200, max_observation_tokens=150, min_recent_messages=2)
    messages = [
        HumanMessage(content=f"old message number {i} " * 20)
        if i % 2 == 0
        else AIMessage(content=f"old answer number {i} " * 20)
        for i in range(10)
    ]
    compacted = cm.compact_messages(messages)
    assert len(compacted) < len(messages)
    assert "Earlier Context Summary" in str(compacted[0].content)
    assert compacted[-1].content == messages[-1].content

    long_obs = "HEAD " + ("x" * 5000) + " TAIL"
    truncated = cm.truncate_observation(long_obs)
    assert "HEAD" in truncated
    assert "TAIL" in truncated
    assert "truncated for context budget" in truncated


def test_shared_context_isolates_dependency_reads():
    sc = SharedContext()
    sc.publish("t1", "researcher", "Gather docs", "Found fact A")
    sc.publish("t2", "coder", "Unrelated sibling", "Raw noisy debug output")

    dep_ctx = sc.build_dependency_context(["t1"])
    assert "Found fact A" in dep_ctx
    assert "Raw noisy debug output" not in dep_ctx


def test_scoped_tool_registry_enforces_least_privilege():
    registry = ToolRegistry()
    registry.register(_StubTool("search", ["web_search"]))
    registry.register(_StubTool("powershell_run", ["os_powershell"]))
    registry.register(_StubTool("read_file", ["file_system"]))

    researcher = ScopedToolRegistry(registry, get_role_spec("researcher"))
    assert {t.name for t in researcher.list_tools()} == {"search", "read_file"}
    assert researcher.get_tool("powershell_run") is None
    assert researcher.get_tool("search") is not None

    operator = ScopedToolRegistry(registry, get_role_spec("os_operator"))
    assert {t.name for t in operator.list_tools()} == {"powershell_run"}
    assert operator.get_tool("search") is None


def test_normalize_plan_handles_cycles_and_bad_deps():
    tasks = normalize_plan(
        [
            {"id": "a", "title": "A", "goal": "do A", "role": "researcher", "depends_on": ["b", "missing"]},
            {"id": "b", "title": "B", "goal": "do B", "role": "coder", "depends_on": ["a"]},
        ],
        "fallback goal",
    )
    waves = _topological_waves(tasks)
    assert len(waves) == 2
    assert all("missing" not in t.depends_on for t in tasks)


@pytest.mark.asyncio()
async def test_swarm_executes_parallel_waves_respects_deps_and_synthesizes(monkeypatch):
    active = 0
    peak_active = 0
    seen_worker_goals: dict[str, str] = {}

    class FakeLLM:
        async def generate(self, **kwargs):
            system = kwargs.get("system", "")
            prompt = kwargs.get("prompt", "")
            if "Swarm Coordinator" in system:
                return {
                    "response": (
                        '{"subtasks": ['
                        '{"id": "t1", "title": "Research A", "goal": "Find A", "role": "researcher", "depends_on": []},'
                        '{"id": "t2", "title": "Research B", "goal": "Find B", "role": "researcher", "depends_on": []},'
                        '{"id": "t3", "title": "Verify", "goal": "Check A and B", "role": "verifier", "depends_on": ["t1", "t2"]}'
                        "]}"
                    )
                }
            if "Swarm Synthesizer" in system:
                assert "Result for t1" in prompt and "Result for t2" in prompt
                return {"response": "Synthesized answer combining t1, t2, and t3."}
            if "Verification specialist" in system and "Draft Answer:" in prompt:
                return {"response": "OK"}
            raise AssertionError(f"Unexpected LLM call: {system[:60]}")

    async def fake_worker_run(self, goal, **_kwargs):
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        await asyncio.sleep(0.05)
        active -= 1
        for tid in ("t1", "t2", "t3"):
            if f"({tid}):" in goal:
                seen_worker_goals[tid] = goal
                return f"Result for {tid}", [f"Thought: worked {tid}"]
        return "done", []

    monkeypatch.setattr(swarm_module, "get_llm_service", lambda: FakeLLM())
    monkeypatch.setattr(
        "kimiko.agents.engine.AgentEngine.run", fake_worker_run
    )

    orchestrator = SwarmOrchestrator(tool_registry=ToolRegistry(), max_concurrency=2, verify=True)
    result = await orchestrator.run("Investigate A and B and verify")

    assert peak_active == 2
    assert len(result.plan) == 3
    assert [r.status for r in result.results] == ["completed", "completed", "completed"]
    assert "Result for t1" in seen_worker_goals["t3"]
    assert "Result for t2" in seen_worker_goals["t3"]
    assert "Result for t2" not in seen_worker_goals["t1"]
    assert "Synthesized answer" in result.answer


@pytest.mark.asyncio()
async def test_swarm_handles_subtask_timeout_without_crashing(monkeypatch):
    class FakeLLM:
        async def generate(self, **kwargs):
            system = kwargs.get("system", "")
            if "Swarm Coordinator" in system:
                return {"response": '{"subtasks": [{"id": "t1", "title": "Slow", "goal": "Sleep", "role": "researcher", "depends_on": []}]}'}
            return {"response": "Fallback synthesis"}

    async def slow_worker(self, **_kwargs):
        await asyncio.sleep(5)
        return "never", []

    monkeypatch.setattr(swarm_module, "get_llm_service", lambda: FakeLLM())
    monkeypatch.setattr("kimiko.agents.engine.AgentEngine.run", slow_worker)

    orchestrator = SwarmOrchestrator(tool_registry=ToolRegistry(), subtask_timeout=1.0)
    result = await orchestrator.run("Slow goal")
    assert result.results[0].status == "timeout"
    assert "Timed out" in (result.results[0].error or "")


def test_swarm_endpoints_roles_and_run(monkeypatch):
    app = FastAPI()
    app.include_router(agent_routes.router)
    app.dependency_overrides[verify_api_key] = lambda: {"user_id": "default", "role": "admin"}
    app.dependency_overrides[rate_limit_middleware] = lambda: None

    async def noop(*_a, **_kw):
        return None

    async def fake_history(_sid):
        return []

    async def fake_swarm_run(**_kw):
        return SimpleNamespace(
            goal="test goal",
            answer="swarm answer",
            plan=[],
            results=[],
            trace=["Plan: 1 subtasks"],
            verification_note=None,
        )

    fake_orch = SimpleNamespace(
        memory=SimpleNamespace(add_message=noop, get_conversation=fake_history),
        scheduler=SimpleNamespace(schedule_chat=noop, schedule_vision=noop),
        swarm_orchestrator=SimpleNamespace(run=fake_swarm_run),
    )
    app.dependency_overrides[get_orchestrator] = lambda: fake_orch
    monkeypatch.setattr(RateLimitManager, "check_agent_steps", noop)
    monkeypatch.setattr(RateLimitManager, "record_agent_step", noop)

    with TestClient(app) as client:
        roles_resp = client.get("/agent/swarm/roles")
        assert roles_resp.status_code == 200
        role_names = {r["name"] for r in roles_resp.json()["roles"]}
        assert {"researcher", "coder", "os_operator", "verifier", "generalist"}.issubset(role_names)

        run_resp = client.post("/agent/swarm/run", json={"goal": "test goal"})
        assert run_resp.status_code == 200
        assert run_resp.json()["answer"] == "swarm answer"

    app.dependency_overrides.clear()
