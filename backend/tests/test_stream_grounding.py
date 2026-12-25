"""Regression test: streaming path applies citation/grounding checks (issue #16)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import prometheus_client.context_managers
import pytest

from kimiko.core import orchestrator as orchestrator_module
from kimiko.core import streaming as streaming_module
from kimiko.core.orchestrator import RequestOrchestrator
from kimiko.core.streaming import StreamingEngine
from kimiko.models.schemas import ChatRequest, Intent, Message, Role, StreamEventType

StreamSetup = tuple[RequestOrchestrator, list[Message], list[float], asyncio.Event]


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
        event async for event in orchestrator.process_stream(request, db=None, request_id="r1")
    ]

    assert generation._sum.get() > before
    grounding = json.loads(events[-1]["data"])
    assert grounding["event"] == "grounding"
    assert "[Source: fake-source]" not in grounding["data"]
    assert "Paris" in grounding["data"]
    assert saved[-1].role == Role.ASSISTANT
    assert saved[-1].content == grounding["data"]
    assert StreamEventType.TOKEN.value == "token"


@pytest.mark.asyncio()
async def test_validate_citations_preserves_user_facts_for_fact_store():
    orchestrator = RequestOrchestrator.__new__(RequestOrchestrator)
    results = [SimpleNamespace(source="fact_store", metadata={})]
    text = "You live in Tokyo [Source: User Facts]."
    validated = await orchestrator._validate_citations(text, results)
    assert "[Source: User Facts]" in validated


@pytest.fixture()
def stream_setup(monkeypatch: pytest.MonkeyPatch) -> StreamSetup:
    orchestrator = RequestOrchestrator.__new__(RequestOrchestrator)
    saved: list[Message] = []

    async def save(session_id: str, message: Message, **kwargs: object) -> None:
        saved.append(message)

    orchestrator.memory = SimpleNamespace(
        add_message=save,
        get_conversation=AsyncMock(return_value=[]),
        get_conversation_summary=AsyncMock(return_value=None),
    )
    result = SimpleNamespace(source="user_facts", text="Paris is the capital of France")
    orchestrator.intent_classifier = SimpleNamespace(
        classify=lambda _: SimpleNamespace(intent=Intent.QUESTION)
    )
    orchestrator.retrieval_engine = SimpleNamespace(retrieve=AsyncMock(return_value=[result]))
    orchestrator._passes_dynamic_threshold = lambda *_: True
    orchestrator.model_router = SimpleNamespace(route=AsyncMock(return_value="timed-stream"))
    orchestrator.context_builder = SimpleNamespace(
        build=lambda **_: {"prompt": "prompt", "system": "system"}
    )
    orchestrator.scheduler = SimpleNamespace(schedule_chat=AsyncMock(), schedule_vision=AsyncMock())
    orchestrator.streaming_engine = StreamingEngine()
    orchestrator._validate_citations = AsyncMock(side_effect=lambda text, _: text)
    orchestrator._verify_grounding = AsyncMock(return_value=True)
    monkeypatch.setattr(
        orchestrator_module, "get_settings", lambda: SimpleNamespace(verify_grounding=True)
    )
    clock = [0.0]
    closed = asyncio.Event()
    monkeypatch.setattr(prometheus_client.context_managers, "default_timer", lambda: clock[0])

    async def tokens(**kwargs: object) -> AsyncIterator[str]:
        try:
            clock[0] += 2
            yield "Paris "
            clock[0] += 3
            yield "France"
        finally:
            closed.set()

    monkeypatch.setattr(
        orchestrator_module, "get_llm_service", lambda: SimpleNamespace(stream=tokens)
    )
    return orchestrator, saved, clock, closed


@pytest.mark.asyncio()
async def test_generation_duration_includes_token_iteration(stream_setup: StreamSetup) -> None:
    orchestrator, saved, _, closed = stream_setup
    generation = orchestrator_module.LLM_GENERATION_DURATION.labels(model="timed-stream")
    before = generation._sum.get()
    events = [
        event
        async for event in orchestrator.process_stream(
            ChatRequest(message="question", session_id="s1")
        )
    ]
    assert generation._sum.get() - before == 5
    assert json.loads(events[-1]["data"])["event"] == "grounding"
    assert saved[-1].role == Role.ASSISTANT
    assert saved[-1].content == "Paris France"
    assert closed.is_set()
    assert streaming_module.STREAM_CONNECTIONS._value.get() == 0


@pytest.mark.asyncio()
@pytest.mark.parametrize("stage", ["tokens", "citations", "grounding", "metadata"])
async def test_disconnect_does_not_persist_partial_assistant_turn(
    stream_setup: StreamSetup, stage: str
) -> None:
    orchestrator, saved, _, closed = stream_setup
    disconnected = asyncio.Event()
    request = ChatRequest(message="question", session_id="s1")
    if stage == "citations":

        async def validate(text: str, results: list[object]) -> str:
            disconnected.set()
            return text

        orchestrator._validate_citations.side_effect = validate
    elif stage == "grounding":

        async def verify(*args: object) -> bool:
            disconnected.set()
            return True

        orchestrator._verify_grounding.side_effect = verify

    events = []
    async for event in orchestrator.process_stream(request, disconnect_event=disconnected):
        payload = json.loads(event["data"])
        events.append(payload)
        if stage == "tokens" and payload["event"] == "token":
            disconnected.set()
        if stage == "metadata" and payload["event"] == "grounding":
            disconnected.set()
    assert saved and all(message.role == Role.USER for message in saved)
    assert closed.is_set()
    assert streaming_module.STREAM_CONNECTIONS._value.get() == 0
    if stage != "metadata":
        assert not any(event["event"] == "grounding" for event in events)
    if stage == "tokens":
        orchestrator._validate_citations.assert_not_awaited()
    if stage in {"tokens", "citations"}:
        orchestrator._verify_grounding.assert_not_awaited()


@pytest.mark.asyncio()
async def test_closing_stream_records_duration_without_persistence(
    stream_setup: StreamSetup,
) -> None:
    orchestrator, saved, clock, closed = stream_setup
    generation = orchestrator_module.LLM_GENERATION_DURATION.labels(model="timed-stream")
    before = generation._sum.get()
    stream = orchestrator.process_stream(ChatRequest(message="question", session_id="s1"))
    await anext(stream)
    clock[0] += 4
    await stream.aclose()
    assert generation._sum.get() - before == 6
    assert all(message.role == Role.USER for message in saved)
    assert closed.is_set()
    assert streaming_module.STREAM_CONNECTIONS._value.get() == 0
    orchestrator._validate_citations.assert_not_awaited()


@pytest.mark.asyncio()
async def test_agent_disconnect_at_completion_does_not_persist_answer(
    stream_setup: StreamSetup,
) -> None:
    orchestrator, saved, _, _ = stream_setup
    disconnected = asyncio.Event()

    async def agent_stream(**kwargs: object) -> AsyncIterator[dict[str, str]]:
        yield {"event": "answer", "data": "partial answer"}
        disconnected.set()

    orchestrator.agent_engine = SimpleNamespace(stream=agent_stream)
    request = ChatRequest(
        message="question", session_id="s1", user_id=orchestrator_module.OS_USER_ID
    )
    _ = [
        event async for event in orchestrator.process_stream(request, disconnect_event=disconnected)
    ]
    assert saved and all(message.role == Role.USER for message in saved)
