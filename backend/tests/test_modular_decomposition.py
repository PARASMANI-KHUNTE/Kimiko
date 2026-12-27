"""Unit tests for decomposed grounding, agent parser, and OS bridge client modules."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from kimiko.agents.parser import parse_action_input_json, parse_agent_response
from kimiko.core.grounding import lexical_grounding_score, validate_citations
from kimiko.services import os_bridge_client


def test_grounding_validates_citations_and_scores_overlap():
    results = [
        SimpleNamespace(
            source="fact_store",
            text="Kimiko runs locally on Ollama with Qdrant vectors",
            metadata={},
        )
    ]
    cleaned = validate_citations(
        "Kimiko uses Ollama [Source: User Facts] and invented docs [Source: Mars Wiki].",
        results,
    )
    assert "[Source: User Facts]" in cleaned
    assert "[Source: Mars Wiki]" not in cleaned
    score = lexical_grounding_score("Kimiko runs Ollama Qdrant", results)
    assert score > 0.7


def test_agent_parser_handles_native_calls_and_react_json():
    native = parse_agent_response(
        {
            "response": "Checking math.",
            "tool_calls": [
                {"function": {"name": "calculator", "arguments": '{"expression":"2+2"}'}}
            ],
        }
    )
    assert native.next_step == "act"
    assert native.action == "calculator"
    assert native.action_input == {"expression": "2+2"}

    react = parse_agent_response(
        {
            "response": (
                " need calc\n"
                "Action: calculator\n"
                'Action Input: ```json\n{"expression": "3*3"}\n``` trailing }'
            )
        }
    )
    assert react.next_step == "act"
    assert react.action == "calculator"
    assert react.action_input == {"expression": "3*3"}

    assert "__parse_error__" in parse_action_input_json("{bad json")


@pytest.mark.asyncio()
async def test_os_bridge_client_submits_and_polls(monkeypatch):
    class FakeResp:
        status_code = 200
        text = "ok"

        @staticmethod
        def json():
            return {"action_id": "abc123"}

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            assert url == "http://127.0.0.1:8001/terminal/run"
            assert json == {"command": "echo hi"}
            return FakeResp()

    async def fake_poll(client, base_url, action_id, headers, **_kw):
        assert action_id == "abc123"
        return "completed", {"success": True, "stdout": "hi\n"}

    monkeypatch.setattr(os_bridge_client.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(os_bridge_client, "poll_bridge_approval", fake_poll)
    monkeypatch.setattr(os_bridge_client, "get_os_bridge_headers", lambda: {"X-Kimiko-Bridge-Token": "tok"})

    outcome, action_id, payload = await os_bridge_client.submit_bridge_action(
        "/terminal/run",
        {"command": "echo hi"},
        bridge_url="http://127.0.0.1:8001",
    )
    assert outcome == "completed"
    assert action_id == "abc123"
    assert payload == {"success": True, "stdout": "hi\n"}
