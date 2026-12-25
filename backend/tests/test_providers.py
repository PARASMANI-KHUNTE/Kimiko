"""Unit tests for the pluggable AI ProviderRegistry and /v1/providers endpoints."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.api.v1 import providers as providers_route
from kimiko.services.provider_registry import ProviderConfig, ProviderRegistry


def test_registry_defaults_and_redaction(tmp_path: Path):
    reg = ProviderRegistry(config_path=tmp_path / "providers.json")
    listed = reg.list_providers()
    ids = {p["id"] for p in listed}
    assert {
        "ollama",
        "openai",
        "anthropic",
        "gemini",
        "openrouter",
        "nvidia",
        "opencode",
        "groq",
        "together",
        "deepseek",
        "mistral",
        "lmstudio",
    }.issubset(ids)
    for item in listed:
        assert "api_key" not in item


def test_registry_upsert_switch_and_persist(tmp_path: Path):
    path = tmp_path / "providers.json"
    reg = ProviderRegistry(config_path=path)
    reg.upsert_provider(
        ProviderConfig(
            id="openrouter",
            name="OpenRouter",
            type="openai_compat",
            base_url="https://openrouter.ai/api/v1",
            default_model="openai/gpt-4o-mini",
            api_key="sk-secret",
            enabled=True,
        )
    )
    active = reg.set_active("openrouter", model="anthropic/claude-3.5-sonnet")
    assert active["provider_id"] == "openrouter"
    assert active["model"] == "anthropic/claude-3.5-sonnet"

    # Reload from disk and verify persistence
    reloaded = ProviderRegistry(config_path=path)
    assert reloaded.active_provider_id == "openrouter"
    assert reloaded.active_model == "anthropic/claude-3.5-sonnet"
    assert reloaded.get_provider("openrouter").api_key == "sk-secret"


@pytest.mark.asyncio
async def test_registry_test_provider_connectivity(tmp_path: Path, monkeypatch):
    reg = ProviderRegistry(config_path=tmp_path / "providers.json")

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_client = AsyncMock()
    fake_client.get.return_value = fake_resp
    fake_client.__aenter__.return_value = fake_client
    fake_client.__aexit__.return_value = None
    monkeypatch.setattr("httpx.AsyncClient", lambda **_kw: fake_client)

    res = await reg.test_provider("ollama")
    assert res["ok"] is True
    assert res["status_code"] == 200
    assert res["latency_ms"] >= 0


def test_providers_api_endpoints(tmp_path: Path, monkeypatch):
    reg = ProviderRegistry(config_path=tmp_path / "providers.json")
    monkeypatch.setattr(providers_route, "get_provider_registry", lambda: reg)

    app = FastAPI()
    app.include_router(providers_route.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: {"role": "admin", "user_id": "u1"}
    app.dependency_overrides[rate_limit_middleware] = lambda: None

    client = TestClient(app)

    resp = client.get("/v1/providers")
    assert resp.status_code == 200
    assert resp.json()["active"]["provider_id"] == "ollama"

    up = client.put(
        "/v1/providers/lmstudio",
        json={
            "name": "LM Studio",
            "type": "openai_compat",
            "base_url": "http://localhost:1234/v1",
            "default_model": "local-model",
            "enabled": True,
        },
    )
    assert up.status_code == 200
    assert up.json()["id"] == "lmstudio"

    sw = client.post("/v1/providers/active", json={"provider_id": "lmstudio"})
    assert sw.status_code == 200
    assert sw.json()["provider_id"] == "lmstudio"
