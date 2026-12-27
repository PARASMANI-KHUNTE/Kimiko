"""Regression tests for agent parsing and per-run isolation (issue #15)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from kimiko.agents import engine as engine_module
from kimiko.agents.engine import AgentEngine


class FakeGraph:
    def __init__(self):
        self.state = None

    async def ainvoke(self, state):
        self.state = state
        return {
            **state,
            "messages": state["messages"] + [AIMessage(content="Final Answer: done")],
            "trace": ["Thought: done"],
        }


@pytest.mark.asyncio()
async def test_run_uses_per_run_max_steps_without_mutating_engine():
    agent = AgentEngine.__new__(AgentEngine)
    agent.max_steps = 5
    agent._graph = FakeGraph()

    answer, trace = await agent.run("calculate", max_steps=9)

    assert answer == "done"
    assert trace == ["Thought: done"]
    assert agent._graph.state["max_steps"] == 9
    assert agent.max_steps == 5


@pytest.mark.asyncio()
async def test_reason_parses_first_json_object_after_action_input(monkeypatch):
    agent = AgentEngine.__new__(AgentEngine)
    agent.registry = SimpleNamespace(list_tools=lambda: [])
    agent.max_steps = 5

    class FakeLLM:
        async def generate(self, **kwargs):
            return {
                "response": (
                    "Thought: use the calculator\n"
                    "Action: calculator\n"
                    'Action Input: {"expression": "1+1"} trailing }\n'
                    "Final Answer: 2"
                )
            }

    monkeypatch.setattr(engine_module, "get_llm_service", lambda: FakeLLM())
    settings = SimpleNamespace(default_model="test-model", os_vision_model="test-vision")
    monkeypatch.setattr(
        "kimiko.config.get_settings",
        lambda: settings,
    )

    state = {
        "messages": [HumanMessage(content="what is 1+1")],
        "step_count": 0,
        "max_steps": 5,
        "images": [],
        "trace": [],
    }
    update = await agent.reason(state)

    assert update["action"] == "calculator"
    assert update["action_input"] == {"expression": "1+1"}
    assert update["next_step"] == "act"


@pytest.mark.asyncio()
async def test_stream_emits_live_events_from_astream():
    class StreamingFakeGraph:
        async def astream(self, state, stream_mode="updates"):
            assert stream_mode == "updates"
            yield {
                "reason": {
                    "step_count": 1,
                    "thought": "Need to calculate 2+2",
                    "action": "calculator",
                    "action_input": {"expression": "2+2"},
                    "next_step": "act",
                    "messages": [AIMessage(content="Thought: Need to calculate 2+2\nAction: calculator")],
                    "trace": ["Thought: Need to calculate 2+2"],
                }
            }
            yield {
                "act": {
                    "observation": "4",
                    "messages": [HumanMessage(content="Observation: 4")],
                    "trace": ["Thought: Need to calculate 2+2", "Observation: 4"],
                }
            }
            yield {
                "reason": {
                    "step_count": 2,
                    "thought": "I have the result",
                    "next_step": "end",
                    "messages": [AIMessage(content="Thought: I have the result\nFinal Answer: 4")],
                    "trace": [
                        "Thought: Need to calculate 2+2",
                        "Observation: 4",
                        "Thought: I have the result",
                    ],
                }
            }

    agent = AgentEngine.__new__(AgentEngine)
    agent.max_steps = 5
    agent._graph = StreamingFakeGraph()

    events = [ev async for ev in agent.stream("what is 2+2")]
    assert [ev["event"] for ev in events] == [
        "thought",
        "tool_call",
        "observation",
        "thought",
        "answer",
        "done",
    ]
    assert events[1]["tool"] == "calculator"
    assert events[1]["input"] == {"expression": "2+2"}
    assert events[2]["data"] == "4"
    assert events[4]["data"] == "4"


@pytest.mark.asyncio()
async def test_stream_falls_back_when_graph_lacks_astream():
    agent = AgentEngine.__new__(AgentEngine)
    agent.max_steps = 5
    agent._graph = FakeGraph()

    events = [ev async for ev in agent.stream("calculate")]
    assert [ev["event"] for ev in events] == ["thought", "answer", "done"]
    assert events[1]["data"] == "done"


@pytest.mark.asyncio()
async def test_langgraph_preserves_action_input_between_reason_and_act(monkeypatch):
    from pydantic import BaseModel

    from kimiko.tools.base import BaseTool
    from kimiko.tools.registry import ToolRegistry

    class _EchoArgs(BaseModel):
        msg: str

    class _EchoTool(BaseTool):
        def __init__(self):
            super().__init__(name="echo", description="echo", capabilities=[])
            self.received = []

        @property
        def args_schema(self):
            return _EchoArgs

        async def run(self, msg: str) -> str:
            self.received.append(msg)
            return f"echo:{msg}"

    tool = _EchoTool()
    registry = ToolRegistry()
    registry.register(tool)

    calls = iter([
        {"response": 'Thought: call echo\nAction: echo\nAction Input: {"msg": "hello"}'},
        {"response": "Thought: done\nFinal Answer: echo:hello"},
    ])

    class FakeLLM:
        async def generate(self, **kwargs):
            return next(calls)

    monkeypatch.setattr(engine_module, "get_llm_service", lambda: FakeLLM())
    monkeypatch.setattr(
        "kimiko.config.get_settings",
        lambda: SimpleNamespace(default_model="test-model", os_vision_model="test-vision"),
    )

    agent = AgentEngine(tool_registry=registry, max_steps=4)
    answer, _trace = await agent.run("say hello")

    assert tool.received == ["hello"]
    assert answer == "echo:hello"


@pytest.mark.asyncio()
async def test_invalid_action_input_json_surfaces_parse_error_observation(monkeypatch):
    agent = AgentEngine.__new__(AgentEngine)
    agent.registry = SimpleNamespace(list_tools=lambda: [])
    agent.max_steps = 5

    class FakeLLM:
        async def generate(self, **kwargs):
            return {"response": "Thought: bad json\nAction: echo\nAction Input: {bad json"}

    monkeypatch.setattr(engine_module, "get_llm_service", lambda: FakeLLM())
    monkeypatch.setattr(
        "kimiko.config.get_settings",
        lambda: SimpleNamespace(default_model="test-model", os_vision_model="test-vision"),
    )

    state = agent._build_initial_state("test")
    update = await agent.reason(state)
    assert "__parse_error__" in update["action_input"]

    act_res = await agent.act({**state, **update})
    assert "Invalid JSON in Action Input" in act_res["observation"]
    assert "Observation:" in act_res["messages"][0].content


def test_tool_executor_is_path_safe_normalizes_case(tmp_path):
    import os

    from kimiko.tools.executor import ToolExecutor

    allowed_dir = tmp_path / "AllowedDir"
    allowed_dir.mkdir()
    target = allowed_dir / "file.txt"
    target.write_text("ok", encoding="utf-8")

    executor = ToolExecutor(allowed_paths=[str(allowed_dir)])
    assert executor.is_path_safe(str(target)) is True
    assert executor.is_path_safe(os.path.normcase(str(target))) is True
    if os.name == "nt":
        assert executor.is_path_safe(str(target).lower()) is True
        assert executor.is_path_safe(str(target).upper()) is True
    else:
        assert executor.is_path_safe(str(target).lower()) is False


@pytest.mark.asyncio()
async def test_reason_uses_registry_schemas_and_handles_native_tool_calls(monkeypatch):
    from pydantic import BaseModel

    from kimiko.tools.base import BaseTool
    from kimiko.tools.registry import ToolRegistry

    class _CalcArgs(BaseModel):
        expression: str

    class _CalcTool(BaseTool):
        def __init__(self):
            super().__init__(name="calculator", description="calc", capabilities=["math"])

        @property
        def args_schema(self):
            return _CalcArgs

        async def run(self, expression: str) -> str:
            return "4"

    registry = ToolRegistry()
    registry.register(_CalcTool())
    agent = AgentEngine(tool_registry=registry, max_steps=4)

    captured = {}

    class FakeLLM:
        async def generate(self, **kwargs):
            captured.update(kwargs)
            return {
                "response": "Calling calculator.",
                "tool_calls": [
                    {
                        "function": {
                            "name": "calculator",
                            "arguments": '{"expression": "2+2"}',
                        }
                    }
                ],
            }

    monkeypatch.setattr(engine_module, "get_llm_service", lambda: FakeLLM())
    monkeypatch.setattr(
        "kimiko.config.get_settings",
        lambda: SimpleNamespace(default_model="test-model", os_vision_model="test-vision"),
    )

    state = agent._build_initial_state("what is 2+2")
    update = await agent.reason(state)
    assert "calculator" in captured["system"]
    assert update["action"] == "calculator"
    assert update["action_input"] == {"expression": "2+2"}
    assert update["next_step"] == "act"


@pytest.mark.asyncio()
async def test_list_dir_tool_sandboxes_and_lists_entries(tmp_path):
    from kimiko.tools.core import ListDirTool

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (allowed / "sub").mkdir()
    (allowed / "a.txt").write_text("hi", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()

    tool = ListDirTool([str(allowed)])
    out = await tool.run(str(allowed))
    assert "[DIR] sub" in out
    assert "[FILE] a.txt" in out
    assert "Access denied" in await tool.run(str(outside))


@pytest.mark.asyncio()
async def test_serpapi_provider_formats_results_and_handles_missing_key(monkeypatch):
    from kimiko.tools.search_providers import SerpApiProvider

    assert await SerpApiProvider("").search("kimiko") == []

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "organic_results": [
                    {"title": "Kimiko", "link": "https://example.com", "snippet": "AI"}
                ]
            }

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None):
            assert params["q"] == "kimiko"
            return FakeResp()

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    results = await SerpApiProvider("test-key").search("kimiko", max_results=3)
    assert results == [
        {
            "title": "Kimiko",
            "link": "https://example.com",
            "snippet": "AI",
            "source": "SerpAPI",
        }
    ]
