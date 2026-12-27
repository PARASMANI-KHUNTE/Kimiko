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
            {"model": "qwen3.5:4b", "prompt": "", "stream": False, "keep_alive": "5m"},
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
            {"model": "qwen3.5", "prompt": "", "stream": False, "keep_alive": "5m"},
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
