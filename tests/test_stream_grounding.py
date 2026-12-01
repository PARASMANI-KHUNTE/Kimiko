"""Regression test: streaming path applies citation/grounding checks (issue #16)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from kimiko.core import orchestrator as orchestrator_module
from kimiko.core.orchestrator import RequestOrchestrator
from kimiko.models.schemas import ChatRequest, Intent, Message, Role, StreamEventType


@pytest.mark.asyncio()
async def test_process_stream_validates_citations_and_records_metrics(monkeypatch):
    orchestrator = RequestOrchestrator.__new__(RequestOrchestrator)
    saved: list[Message] = []

    async def add_message(session_id, message, **kwargs):
        saved.append(message)

    async def get_conversation_summary(session_id):
        return None

    async def get_conversation(session_id):
        return []

    orchestrator.memory = SimpleNamespace(
        add_message=add_message,
        get_conversation=get_conversation,
        get_conversation_summary=get_conversation_summary,
    )
    orchestrator.intent_classifier = SimpleNamespace(
        classify=lambda _: SimpleNamespace(intent=Intent.QUESTION)
    )
    orchestrator._passes_dynamic_threshold = lambda _result, _threshold: True

    result = SimpleNamespace(source="user_facts", text="The capital of France is Paris")

    async def retrieve(**kwargs):
        return [result]

    orchestrator.retrieval_engine = SimpleNamespace(retrieve=retrieve)
    async def route(**kwargs):
        return "test-model"

    orchestrator.model_router = SimpleNamespace(route=route)
    orchestrator.context_builder = SimpleNamespace(
        build=lambda **kwargs: {"prompt": "prompt", "system": "system"}
    )

    async def schedule(_model):
        return None

    orchestrator.scheduler = SimpleNamespace(schedule_chat=schedule, schedule_vision=schedule)

    async def tokens(**kwargs):
        yield "Paris [Source: fake-source]"

    monkeypatch.setattr(
        orchestrator_module,
        "get_llm_service",
        lambda: SimpleNamespace(stream=tokens),
    )

    async def stream_response(stream, model, **kwargs):
        async for token in stream:
            yield {"data": json.dumps({"event": "token", "data": token})}

    orchestrator.streaming_engine = SimpleNamespace(stream_response=stream_response)
    monkeypatch.setattr(
        orchestrator_module,
        "get_settings",
        lambda: SimpleNamespace(verify_grounding=False),
    )

    generation = orchestrator_module.LLM_GENERATION_DURATION.labels(model="test-model")
    before = generation._sum.get()

    request = ChatRequest(message="What is the capital of France?", session_id="s1")
    events = [
        event
        async for event in orchestrator.process_stream(request, db=None, request_id="r1")
    ]

    assert generation._sum.get() > before
    grounding = json.loads(events[-1]["data"])
    assert grounding["event"] == "grounding"
    assert "[Source: fake-source]" not in grounding["data"]
    assert "Paris" in grounding["data"]
    assert saved[-1].role == Role.ASSISTANT
    assert saved[-1].content == grounding["data"]
    assert StreamEventType.TOKEN.value == "token"
