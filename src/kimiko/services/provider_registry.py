"""Pluggable AI provider registry with lightweight httpx adapters & runtime switching.

Supports:
- ollama: Local Ollama server
- openai_compat: OpenAI, OpenRouter, Together, Groq, vLLM, LM Studio, etc.
- anthropic: Anthropic Claude Messages API
- gemini: Google Gemini generateContent API
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Literal

import httpx
import structlog
from pydantic import BaseModel, Field

from kimiko.config import get_settings

logger = structlog.get_logger(__name__)

ProviderType = Literal["ollama", "openai_compat", "anthropic", "gemini"]


class ProviderConfig(BaseModel):
    """Configuration for a single AI provider."""

    id: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(..., min_length=1, max_length=120)
    type: ProviderType
    base_url: str = Field(..., min_length=1)
    default_model: str = Field(..., min_length=1)
    api_key: str | None = None
    enabled: bool = True

    def to_public(self, active_id: str) -> dict[str, Any]:
        """Serialize provider metadata without exposing raw API keys."""
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "base_url": self.base_url,
            "default_model": self.default_model,
            "has_api_key": bool(self.api_key),
            "enabled": self.enabled,
            "active": self.id == active_id,
        }


class ProviderRegistry:
    """In-memory + JSON-persisted registry of selectable AI providers."""

    def __init__(self, config_path: Path | None = None) -> None:
        env_path = os.environ.get("KIMIKO_PROVIDER_CONFIG_PATH")
        self.config_path = config_path or (
            Path(env_path) if env_path else Path.home() / ".kimiko" / "providers.json"
        )
        self._providers: dict[str, ProviderConfig] = {}
        self.active_provider_id: str = "ollama"
        self.active_model: str = get_settings().default_model
        self._load_defaults()
        self._load_from_disk()

    def _load_defaults(self) -> None:
        settings = get_settings()
        defaults = [
            ProviderConfig(
                id="ollama",
                name="Ollama (Local)",
                type="ollama",
                base_url=settings.ollama_base_url,
                default_model=settings.default_model,
                enabled=True,
            ),
            ProviderConfig(
                id="openai",
                name="OpenAI / Compatible",
                type="openai_compat",
                base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                default_model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
                api_key=os.environ.get("OPENAI_API_KEY") or None,
                enabled=bool(os.environ.get("OPENAI_API_KEY")),
            ),
            ProviderConfig(
                id="anthropic",
                name="Anthropic Claude",
                type="anthropic",
                base_url="https://api.anthropic.com/v1",
                default_model=os.environ.get("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest"),
                api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
                enabled=bool(os.environ.get("ANTHROPIC_API_KEY")),
            ),
            ProviderConfig(
                id="gemini",
                name="Google Gemini",
                type="gemini",
                base_url="https://generativelanguage.googleapis.com/v1beta",
                default_model=os.environ.get("GEMINI_MODEL", "gemini-2.0-flash"),
                api_key=os.environ.get("GEMINI_API_KEY") or None,
                enabled=bool(os.environ.get("GEMINI_API_KEY")),
            ),
            ProviderConfig(
                id="openrouter",
                name="OpenRouter",
                type="openai_compat",
                base_url=os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
                default_model=os.environ.get("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
                api_key=os.environ.get("OPENROUTER_API_KEY") or None,
                enabled=bool(os.environ.get("OPENROUTER_API_KEY")),
            ),
            ProviderConfig(
                id="nvidia",
                name="NVIDIA NIM",
                type="openai_compat",
                base_url=os.environ.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
                default_model=os.environ.get("NVIDIA_MODEL", "meta/llama-3.1-70b-instruct"),
                api_key=os.environ.get("NVIDIA_API_KEY") or None,
                enabled=bool(os.environ.get("NVIDIA_API_KEY")),
            ),
            ProviderConfig(
                id="opencode",
                name="OpenCode",
                type="openai_compat",
                base_url=os.environ.get("OPENCODE_BASE_URL", "https://opencode.ai/zen/v1"),
                default_model=os.environ.get("OPENCODE_MODEL", "gpt-4o-mini"),
                api_key=os.environ.get("OPENCODE_API_KEY") or None,
                enabled=bool(os.environ.get("OPENCODE_API_KEY")),
            ),
            ProviderConfig(
                id="groq",
                name="Groq",
                type="openai_compat",
                base_url=os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
                default_model=os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
                api_key=os.environ.get("GROQ_API_KEY") or None,
                enabled=bool(os.environ.get("GROQ_API_KEY")),
            ),
            ProviderConfig(
                id="together",
                name="Together AI",
                type="openai_compat",
                base_url=os.environ.get("TOGETHER_BASE_URL", "https://api.together.xyz/v1"),
                default_model=os.environ.get("TOGETHER_MODEL", "meta-llama/Llama-3.3-70B-Instruct-Turbo"),
                api_key=os.environ.get("TOGETHER_API_KEY") or None,
                enabled=bool(os.environ.get("TOGETHER_API_KEY")),
            ),
            ProviderConfig(
                id="deepseek",
                name="DeepSeek",
                type="openai_compat",
                base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
                default_model=os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
                api_key=os.environ.get("DEEPSEEK_API_KEY") or None,
                enabled=bool(os.environ.get("DEEPSEEK_API_KEY")),
            ),
            ProviderConfig(
                id="mistral",
                name="Mistral AI",
                type="openai_compat",
                base_url=os.environ.get("MISTRAL_BASE_URL", "https://api.mistral.ai/v1"),
                default_model=os.environ.get("MISTRAL_MODEL", "mistral-small-latest"),
                api_key=os.environ.get("MISTRAL_API_KEY") or None,
                enabled=bool(os.environ.get("MISTRAL_API_KEY")),
            ),
            ProviderConfig(
                id="lmstudio",
                name="LM Studio (Local)",
                type="openai_compat",
                base_url=os.environ.get("LMSTUDIO_BASE_URL", "http://localhost:1234/v1"),
                default_model=os.environ.get("LMSTUDIO_MODEL", "local-model"),
                enabled=True,
            ),
        ]
        for cfg in defaults:
            self._providers[cfg.id] = cfg

    def _load_from_disk(self) -> None:
        if not self.config_path.exists():
            return
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            for item in raw.get("providers", []):
                cfg = ProviderConfig(**item)
                self._providers[cfg.id] = cfg
            active_id = raw.get("active_provider_id")
            if isinstance(active_id, str) and active_id in self._providers:
                self.active_provider_id = active_id
            active_model = raw.get("active_model")
            if isinstance(active_model, str) and active_model:
                self.active_model = active_model
        except Exception as exc:
            logger.warning("provider_config_load_failed", path=str(self.config_path), error=str(exc))

    def _save_to_disk(self) -> None:
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "active_provider_id": self.active_provider_id,
                "active_model": self.active_model,
                "providers": [p.model_dump() for p in self._providers.values()],
            }
            self.config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("provider_config_save_failed", path=str(self.config_path), error=str(exc))

    def list_providers(self) -> list[dict[str, Any]]:
        """Return public views of all configured providers."""
        return [p.to_public(self.active_provider_id) for p in self._providers.values()]

    def get_provider(self, provider_id: str) -> ProviderConfig | None:
        return self._providers.get(provider_id)

    def get_active(self) -> dict[str, Any]:
        cfg = self._providers.get(self.active_provider_id)
        return {
            "provider_id": self.active_provider_id,
            "model": self.active_model,
            "provider": cfg.to_public(self.active_provider_id) if cfg else None,
        }

    def upsert_provider(self, cfg: ProviderConfig) -> dict[str, Any]:
        """Add or update a provider configuration and persist it."""
        existing = self._providers.get(cfg.id)
        if existing is not None and cfg.api_key is None:
            # Preserve existing key when updating non-secret fields
            cfg = cfg.model_copy(update={"api_key": existing.api_key})
        self._providers[cfg.id] = cfg
        self._save_to_disk()
        return cfg.to_public(self.active_provider_id)

    def set_active(self, provider_id: str, model: str | None = None) -> dict[str, Any]:
        """Switch the active provider (and optional model) at runtime."""
        cfg = self._providers.get(provider_id)
        if cfg is None:
            raise KeyError(f"Unknown provider '{provider_id}'")
        if not cfg.enabled:
            raise ValueError(f"Provider '{provider_id}' is disabled")
        self.active_provider_id = provider_id
        self.active_model = model or cfg.default_model
        self._save_to_disk()
        logger.info(
            "active_provider_switched",
            provider_id=self.active_provider_id,
            model=self.active_model,
        )
        return self.get_active()

    async def test_provider(self, provider_id: str) -> dict[str, Any]:
        """Check connectivity & latency for a provider."""
        cfg = self._providers.get(provider_id)
        if cfg is None:
            raise KeyError(f"Unknown provider '{provider_id}'")

        base = cfg.base_url.rstrip("/")
        headers: dict[str, str] = {}
        url = f"{base}/api/tags"
        if cfg.type == "openai_compat":
            url = f"{base}/models"
            if cfg.api_key:
                headers["Authorization"] = f"Bearer {cfg.api_key}"
        elif cfg.type == "anthropic":
            url = f"{base}/models"
            if cfg.api_key:
                headers["x-api-key"] = cfg.api_key
                headers["anthropic-version"] = "2023-06-01"
        elif cfg.type == "gemini":
            url = f"{base}/models"
            if cfg.api_key:
                url = f"{url}?key={cfg.api_key}"

        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers)
            latency_ms = round((time.monotonic() - start) * 1000, 1)
            ok = 200 <= resp.status_code < 300
            return {
                "provider_id": provider_id,
                "ok": ok,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "error": None if ok else f"HTTP {resp.status_code}",
            }
        except httpx.HTTPError as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 1)
            return {
                "provider_id": provider_id,
                "ok": False,
                "status_code": None,
                "latency_ms": latency_ms,
                "error": str(exc),
            }


_registry: ProviderRegistry | None = None


def get_provider_registry() -> ProviderRegistry:
    """Return the process-wide ProviderRegistry singleton."""
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry
