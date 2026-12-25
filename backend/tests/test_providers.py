"""Unit tests for the pluggable AI ProviderRegistry, DynamicLLMService, and /v1/providers API."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.api.v1 import providers as providers_route
from kimiko.services.llm import DynamicLLMService
from kimiko.services.provider_registry import (
    ProviderConfig,
    ProviderRegistry,
    validate_base_url,
)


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


def test_validate_base_url_blocks_ssrf_and_metadata():
    assert validate_base_url("http://localhost:11434/") == "http://localhost:11434"
    assert validate_base_url("https://openrouter.ai/api/v1") == "https://openrouter.ai/api/v1"
    for bad in (
        "file:///etc/passwd",
        "ftp://example.com",
        "http://169.254.169.254/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1",
    ):
        with pytest.raises(ValueError):
            validate_base_url(bad)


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
    # Empty api_key preserves existing key
    reg.upsert_provider(
        ProviderConfig(
            id="openrouter",
            name="OpenRouter Updated",
            type="openai_compat",
            base_url="https://openrouter.ai/api/v1",
            default_model="openai/gpt-4o-mini",
            api_key="",
            enabled=True,
        )
    )
    assert reg.get_provider("openrouter").api_key == "sk-secret"

    active = reg.set_active("openrouter", model="anthropic/claude-3.5-sonnet")
    assert active["provider_id"] == "openrouter"
    assert active["model"] == "anthropic/claude-3.5-sonnet"

    # Cannot disable active provider
    with pytest.raises(ValueError):
        reg.upsert_provider(
            ProviderConfig(
                id="openrouter",
                name="OpenRouter",
                type="openai_compat",
                base_url="https://openrouter.ai/api/v1",
                default_model="openai/gpt-4o-mini",
                enabled=False,
            )
        )

    # Reload from disk and verify persistence
    reloaded = ProviderRegistry(config_path=path)
    assert reloaded.active_provider_id == "openrouter"
    assert reloaded.active_model == "anthropic/claude-3.5-sonnet"
    assert reloaded.get_provider("openrouter").api_key == "sk-secret"


@pytest.mark.asyncio
async def test_gemini_uses_header_and_redacts_errors(tmp_path: Path, monkeypatch):
    reg = ProviderRegistry(config_path=tmp_path / "providers.json")
    reg.upsert_provider(
        ProviderConfig(
            id="gemini",
            name="Google Gemini",
            type="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            default_model="gemini-2.0-flash",
            api_key="SUPER-SECRET-GEMINI-KEY",
            enabled=True,
        )
    )

    seen: dict[str, object] = {}

    async def _fake_get(url, headers=None):
        seen["url"] = url
        seen["headers"] = headers
        raise httpx.ConnectError("boom SUPER-SECRET-GEMINI-KEY")

    fake_client = AsyncMock()
    fake_client.get.side_effect = _fake_get
    fake_client.__aenter__.return_value = fake_client
    fake_client.__aexit__.return_value = None
    monkeypatch.setattr("httpx.AsyncClient", lambda **_kw: fake_client)

    res = await reg.test_provider("gemini")
    assert res["ok"] is False
    assert "SUPER-SECRET-GEMINI-KEY" not in str(seen["url"])
    assert seen["headers"]["x-goog-api-key"] == "SUPER-SECRET-GEMINI-KEY"
    assert "SUPER-SECRET-GEMINI-KEY" not in (res["error"] or "")


@pytest.mark.asyncio
async def test_dynamic_llm_service_routes_to_active_provider(tmp_path: Path, monkeypatch):
    reg = ProviderRegistry(config_path=tmp_path / "providers.json")
    reg.upsert_provider(
        ProviderConfig(
            id="nvidia",
            name="NVIDIA NIM",
            type="openai_compat",
            base_url="https://integrate.api.nvidia.com/v1",
            default_model="meta/llama-3.1-70b-instruct",
            api_key="nvapi-test",
            enabled=True,
        )
    )
    monkeypatch.setattr(
        "kimiko.services.provider_registry.get_provider_registry",
        lambda: reg,
    )

    ollama = MagicMock()
    ollama.generate = AsyncMock(return_value={"response": "from-ollama"})
    svc = DynamicLLMService(ollama)

    out_local = await svc.generate("qwen3.5:4b", "hi")
    assert out_local["response"] == "from-ollama"

    reg.set_active("nvidia")
    fake_resp = MagicMock()
    fake_resp.raise_for_status.return_value = None
    fake_resp.json.return_value = {
        "choices": [{"message": {"content": "from-nvidia"}}]
    }
    fake_client = AsyncMock()
    fake_client.post.return_value = fake_resp
    fake_client.__aenter__.return_value = fake_client
    fake_client.__aexit__.return_value = None
    monkeypatch.setattr("httpx.AsyncClient", lambda **_kw: fake_client)

    out_cloud = await svc.generate("qwen3.5:4b", "hi")
    assert out_cloud["response"] == "from-nvidia"
    assert out_cloud["model"] == "meta/llama-3.1-70b-instruct"


def test_providers_api_endpoints_and_delete(tmp_path: Path, monkeypatch):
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

    # Invalid provider_id returns 422 (not 500)
    bad = client.put(
        "/v1/providers/bad$id!",
        json={
            "name": "Bad",
            "type": "openai_compat",
            "base_url": "https://example.com/v1",
            "default_model": "m",
        },
    )
    assert bad.status_code == 422

    up = client.put(
        "/v1/providers/custom-vllm",
        json={
            "name": "Custom vLLM",
            "type": "openai_compat",
            "base_url": "http://localhost:8005/v1",
            "default_model": "local-model",
            "enabled": True,
        },
    )
    assert up.status_code == 200
    assert up.json()["id"] == "custom-vllm"

    sw = client.post("/v1/providers/active", json={"provider_id": "custom-vllm"})
    assert sw.status_code == 200
    assert sw.json()["provider_id"] == "custom-vllm"

    # Cannot delete active provider
    assert client.delete("/v1/providers/custom-vllm").status_code == 400
    # Switch back, then delete succeeds
    assert client.post("/v1/providers/active", json={"provider_id": "ollama"}).status_code == 200
    assert client.delete("/v1/providers/custom-vllm").status_code == 200
    # Cannot delete built-in
    assert client.delete("/v1/providers/openai").status_code == 400
