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
