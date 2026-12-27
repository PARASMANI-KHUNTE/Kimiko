"""Tests for ModelScheduler lifecycle and keep_alive requests (issue #51)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from kimiko.services import model_scheduler as scheduler_module
from kimiko.services.llm import ModelNotAvailableError
from kimiko.services.model_scheduler import ModelScheduler


@pytest.mark.asyncio()
async def test_scheduler_uses_base_url_get_tags_and_empty_prompt(monkeypatch):
    monkeypatch.setattr(
        scheduler_module,
        "get_settings",
        lambda: SimpleNamespace(ollama_base_url="http://127.0.0.1:11434"),
    )

    calls: list[tuple[str, str, str | None, dict | None]] = []

    class FakeAsyncClient:
        def __init__(self, *, base_url=None, timeout=None):
            self.base_url = base_url

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            calls.append(("GET", url, self.base_url, None))
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"models": [{"name": "qwen3.5:4b"}]},
            )

        async def post(self, url, json=None, **kwargs):
            calls.append(("POST", url, self.base_url, json))
            return SimpleNamespace(status_code=200, raise_for_status=lambda: None)

    monkeypatch.setattr(scheduler_module.httpx, "AsyncClient", FakeAsyncClient)

    scheduler = ModelScheduler()
    await scheduler.schedule_chat("qwen3.5:4b")
    await scheduler.release_model("qwen3.5:4b")

    assert calls == [
        ("GET", "/api/tags", "http://127.0.0.1:11434", None),
        (
            "POST",
            "/api/generate",
            "http://127.0.0.1:11434",
            {"model": "qwen3.5:4b", "prompt": "", "stream": False, "keep_alive": "600s"},
        ),
        ("GET", "/api/tags", "http://127.0.0.1:11434", None),
        (
            "POST",
            "/api/generate",
            "http://127.0.0.1:11434",
            {"model": "qwen3.5:4b", "prompt": "", "stream": False, "keep_alive": "0s"},
        ),
    ]


@pytest.mark.asyncio()
async def test_scheduler_raises_model_not_available_when_missing(monkeypatch):
    monkeypatch.setattr(
        scheduler_module,
        "get_settings",
        lambda: SimpleNamespace(ollama_base_url="http://127.0.0.1:11434"),
    )

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return SimpleNamespace(status_code=200, json=lambda: {"models": []})

    monkeypatch.setattr(scheduler_module.httpx, "AsyncClient", FakeAsyncClient)

    scheduler = ModelScheduler()
    with pytest.raises(ModelNotAvailableError):
        await scheduler.schedule_vision("missing-model")


@pytest.mark.asyncio()
async def test_scheduler_reuses_ollama_service_and_matches_bare_tag(monkeypatch):
    posted: list[tuple[str, dict]] = []

    class FakeClient:
        async def post(self, url, json=None, **kwargs):
            posted.append((url, json))
            return SimpleNamespace(status_code=200, raise_for_status=lambda: None)

    class FakeOllama:
        _client = FakeClient()

        async def list_models(self):
            return [{"name": "qwen3.5:4b"}]

    scheduler = ModelScheduler(ollama_service=FakeOllama())
    await scheduler.schedule_chat("qwen3.5")
    assert posted == [
        (
            "/api/generate",
            {"model": "qwen3.5", "prompt": "", "stream": False, "keep_alive": "600s"},
        )
    ]


@pytest.mark.asyncio()
async def test_scheduler_ignores_non_200_tags_instead_of_raising(monkeypatch):
    monkeypatch.setattr(
        scheduler_module,
        "get_settings",
        lambda: SimpleNamespace(ollama_base_url="http://127.0.0.1:11434"),
    )

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return SimpleNamespace(status_code=503, json=lambda: {})

    monkeypatch.setattr(scheduler_module.httpx, "AsyncClient", FakeAsyncClient)

    scheduler = ModelScheduler()
    await scheduler.schedule_chat("qwen3.5:4b")


@pytest.mark.asyncio()
async def test_scheduler_uses_configured_model_idle_timeout(monkeypatch):
    monkeypatch.setattr(
        scheduler_module,
        "get_settings",
        lambda: SimpleNamespace(
            ollama_base_url="http://127.0.0.1:11434",
            model_idle_timeout=180,
        ),
    )
    scheduler = ModelScheduler()
    assert scheduler.schedules["chat"] == "180s"
    assert scheduler.schedules["vision"] == "30s"


def test_context_builder_truncates_history_past_safety_margin(monkeypatch):
    from kimiko.config import Environment, get_settings
    from kimiko.core.context_builder import ContextBuilder
    from kimiko.models.schemas import Message, Role

    monkeypatch.setenv("KIMIKO_ENV", Environment.DEVELOPMENT.value)
    monkeypatch.setenv("KIMIKO_CONTEXT_SAFETY_MARGIN", "0.04")
    get_settings.cache_clear()
    try:
        builder = ContextBuilder()
        msgs = [Message(role=Role.USER, content="history item " * 80) for _ in range(5)]
        built = builder.build(
            "current question",
            "qwen3.5:4b",
            conversation_history=msgs,
            conversation_summary="old summary " * 40,
        )
        assert "Conversation history:" not in built["prompt"]
        assert "current question" in built["prompt"]
    finally:
        get_settings.cache_clear()
