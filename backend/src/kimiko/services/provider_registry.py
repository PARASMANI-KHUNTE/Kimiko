"""Pluggable AI provider registry with lightweight httpx adapters & runtime switching.

Supports:
- ollama: Local Ollama server
- openai_compat: OpenAI, OpenRouter, Together, Groq, NVIDIA NIM, OpenCode, DeepSeek, Mistral, vLLM, LM Studio
- anthropic: Anthropic Claude Messages API
- gemini: Google Gemini generateContent API
"""

from __future__ import annotations

import ipaddress
import json
import os
import stat
import tempfile
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
import structlog
from pydantic import BaseModel, Field, field_validator

from kimiko.config import get_settings

logger = structlog.get_logger(__name__)

ProviderType = Literal["ollama", "openai_compat", "anthropic", "gemini"]

_BLOCKED_METADATA_HOSTS = frozenset({
    "169.254.169.254",
    "metadata.google.internal",
    "metadata.goog",
    "100.100.100.200",
})


def validate_base_url(url: str) -> str:
    """Validate provider base_url scheme and block cloud-metadata / link-local SSRF targets.

    Localhost / loopback addresses remain allowed for local Ollama, LM Studio, and vLLM servers.
    """
    cleaned = url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("base_url must start with http:// or https://")
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ValueError("base_url must include a valid hostname")
    if hostname in _BLOCKED_METADATA_HOSTS:
        raise ValueError(f"base_url host '{hostname}' is blocked for security")
    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise ValueError(f"base_url IP '{hostname}' is blocked for security")
    except ValueError as exc:
        if "blocked for security" in str(exc):
            raise
        # Non-IP hostname; already checked against metadata deny-list.
    return cleaned


def _redact_secret(text: str, secret: str | None) -> str:
    """Remove any occurrence of ``secret`` from error messages."""
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


class ProviderConfig(BaseModel):
    """Configuration for a single AI provider."""

    id: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(..., min_length=1, max_length=120)
    type: ProviderType
    base_url: str = Field(..., min_length=1)
    default_model: str = Field(..., min_length=1)
    api_key: str | None = None
    enabled: bool = True

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, v: str) -> str:
        return validate_base_url(v)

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


def _env_or_dotenv(key: str, default: str | None = None) -> str | None:
    """Read from process env, falling back to root/cwd .env when run locally."""
    val = os.environ.get(key)
    if val is not None and val != "":
        return val
    return default


def _load_dotenv_if_present() -> None:
    """Load key=value pairs from .env (backend/.env or repo root .env) without overriding env."""
    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parents[4] / ".env",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                k, v = stripped.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
        except Exception:
            continue


class ProviderRegistry:
    """In-memory + JSON-persisted registry of selectable AI providers with async inference."""

    def __init__(self, config_path: Path | None = None) -> None:
        _load_dotenv_if_present()
        env_path = os.environ.get("KIMIKO_PROVIDER_CONFIG_PATH")
        self.config_path = config_path or (
            Path(env_path) if env_path else Path.home() / ".kimiko" / "providers.json"
        )
        self._providers: dict[str, ProviderConfig] = {}
        self._builtin_ids: set[str] = set()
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
                base_url=_env_or_dotenv("OPENAI_BASE_URL", "https://api.openai.com/v1") or "https://api.openai.com/v1",
                default_model=_env_or_dotenv("OPENAI_MODEL", "gpt-4o-mini") or "gpt-4o-mini",
                api_key=_env_or_dotenv("OPENAI_API_KEY"),
                enabled=bool(_env_or_dotenv("OPENAI_API_KEY")),
            ),
            ProviderConfig(
                id="anthropic",
                name="Anthropic Claude",
                type="anthropic",
                base_url="https://api.anthropic.com/v1",
                default_model=_env_or_dotenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest") or "claude-3-5-sonnet-latest",
                api_key=_env_or_dotenv("ANTHROPIC_API_KEY"),
                enabled=bool(_env_or_dotenv("ANTHROPIC_API_KEY")),
            ),
            ProviderConfig(
                id="gemini",
                name="Google Gemini",
                type="gemini",
                base_url="https://generativelanguage.googleapis.com/v1beta",
                default_model=_env_or_dotenv("GEMINI_MODEL", "gemini-2.0-flash") or "gemini-2.0-flash",
                api_key=_env_or_dotenv("GEMINI_API_KEY"),
                enabled=bool(_env_or_dotenv("GEMINI_API_KEY")),
            ),
            ProviderConfig(
                id="openrouter",
                name="OpenRouter",
                type="openai_compat",
                base_url=_env_or_dotenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1") or "https://openrouter.ai/api/v1",
                default_model=_env_or_dotenv("OPENROUTER_MODEL", "openai/gpt-4o-mini") or "openai/gpt-4o-mini",
                api_key=_env_or_dotenv("OPENROUTER_API_KEY"),
                enabled=bool(_env_or_dotenv("OPENROUTER_API_KEY")),
            ),
            ProviderConfig(
                id="nvidia",
                name="NVIDIA NIM",
                type="openai_compat",
                base_url=_env_or_dotenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1") or "https://integrate.api.nvidia.com/v1",
                default_model=_env_or_dotenv("NVIDIA_MODEL", "meta/llama-3.1-70b-instruct") or "meta/llama-3.1-70b-instruct",
                api_key=_env_or_dotenv("NVIDIA_API_KEY"),
                enabled=bool(_env_or_dotenv("NVIDIA_API_KEY")),
            ),
            ProviderConfig(
                id="opencode",
                name="OpenCode",
                type="openai_compat",
                base_url=_env_or_dotenv("OPENCODE_BASE_URL", "https://opencode.ai/zen/v1") or "https://opencode.ai/zen/v1",
                default_model=_env_or_dotenv("OPENCODE_MODEL", "gpt-4o-mini") or "gpt-4o-mini",
                api_key=_env_or_dotenv("OPENCODE_API_KEY"),
                enabled=bool(_env_or_dotenv("OPENCODE_API_KEY")),
            ),
            ProviderConfig(
                id="groq",
                name="Groq",
                type="openai_compat",
                base_url=_env_or_dotenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1") or "https://api.groq.com/openai/v1",
                default_model=_env_or_dotenv("GROQ_MODEL", "llama-3.3-70b-versatile") or "llama-3.3-70b-versatile",
                api_key=_env_or_dotenv("GROQ_API_KEY"),
                enabled=bool(_env_or_dotenv("GROQ_API_KEY")),
            ),
            ProviderConfig(
                id="together",
                name="Together AI",
                type="openai_compat",
                base_url=_env_or_dotenv("TOGETHER_BASE_URL", "https://api.together.xyz/v1") or "https://api.together.xyz/v1",
                default_model=_env_or_dotenv("TOGETHER_MODEL", "meta-llama/Llama-3.3-70B-Instruct-Turbo") or "meta-llama/Llama-3.3-70B-Instruct-Turbo",
                api_key=_env_or_dotenv("TOGETHER_API_KEY"),
                enabled=bool(_env_or_dotenv("TOGETHER_API_KEY")),
            ),
            ProviderConfig(
                id="deepseek",
                name="DeepSeek",
                type="openai_compat",
                base_url=_env_or_dotenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1") or "https://api.deepseek.com/v1",
                default_model=_env_or_dotenv("DEEPSEEK_MODEL", "deepseek-chat") or "deepseek-chat",
                api_key=_env_or_dotenv("DEEPSEEK_API_KEY"),
                enabled=bool(_env_or_dotenv("DEEPSEEK_API_KEY")),
            ),
            ProviderConfig(
                id="mistral",
                name="Mistral AI",
                type="openai_compat",
                base_url=_env_or_dotenv("MISTRAL_BASE_URL", "https://api.mistral.ai/v1") or "https://api.mistral.ai/v1",
                default_model=_env_or_dotenv("MISTRAL_MODEL", "mistral-small-latest") or "mistral-small-latest",
                api_key=_env_or_dotenv("MISTRAL_API_KEY"),
                enabled=bool(_env_or_dotenv("MISTRAL_API_KEY")),
            ),
            ProviderConfig(
                id="lmstudio",
                name="LM Studio (Local)",
                type="openai_compat",
                base_url=_env_or_dotenv("LMSTUDIO_BASE_URL", "http://localhost:1234/v1") or "http://localhost:1234/v1",
                default_model=_env_or_dotenv("LMSTUDIO_MODEL", "local-model") or "local-model",
                enabled=True,
            ),
        ]
        for cfg in defaults:
            self._providers[cfg.id] = cfg
            self._builtin_ids.add(cfg.id)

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
            payload = json.dumps(
                {
                    "active_provider_id": self.active_provider_id,
                    "active_model": self.active_model,
                    "providers": [p.model_dump() for p in self._providers.values()],
                },
                indent=2,
            )
            fd, tmp_name = tempfile.mkstemp(
                prefix=".providers-", suffix=".tmp", dir=str(self.config_path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                if os.name != "nt":
                    os.chmod(tmp_name, stat.S_IRUSR | stat.S_IWUSR)
                os.replace(tmp_name, self.config_path)
            except Exception:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise
        except Exception as exc:
            logger.warning("provider_config_save_failed", path=str(self.config_path), error=str(exc))

    def list_providers(self) -> list[dict[str, Any]]:
        """Return public views of all configured providers."""
        return [p.to_public(self.active_provider_id) for p in self._providers.values()]

    def get_provider(self, provider_id: str) -> ProviderConfig | None:
        return self._providers.get(provider_id)

    def get_active_config(self) -> ProviderConfig:
        cfg = self._providers.get(self.active_provider_id)
        if cfg is None:
            cfg = self._providers["ollama"]
        return cfg

    def get_active(self) -> dict[str, Any]:
        cfg = self._providers.get(self.active_provider_id)
        return {
            "provider_id": self.active_provider_id,
            "model": self.active_model,
            "provider": cfg.to_public(self.active_provider_id) if cfg else None,
        }

    def upsert_provider(self, cfg: ProviderConfig, *, clear_api_key: bool = False) -> dict[str, Any]:
        """Add or update a provider configuration and persist it."""
        if cfg.id == self.active_provider_id and not cfg.enabled:
            raise ValueError(
                f"Cannot disable the currently active provider '{cfg.id}'. Switch providers first."
            )
        existing = self._providers.get(cfg.id)
        if clear_api_key:
            cfg = cfg.model_copy(update={"api_key": None})
        elif existing is not None and not cfg.api_key:
            # Preserve existing key when field is omitted or empty string.
            cfg = cfg.model_copy(update={"api_key": existing.api_key})
        self._providers[cfg.id] = cfg
        self._save_to_disk()
        return cfg.to_public(self.active_provider_id)

    def delete_provider(self, provider_id: str) -> None:
        """Delete a custom provider (built-in and active providers cannot be deleted)."""
        if provider_id not in self._providers:
            raise KeyError(f"Unknown provider '{provider_id}'")
        if provider_id == self.active_provider_id:
            raise ValueError(f"Cannot delete the active provider '{provider_id}'")
        if provider_id in self._builtin_ids:
            raise ValueError(f"Cannot delete built-in provider '{provider_id}'")
        del self._providers[provider_id]
        self._save_to_disk()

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

    def _auth_headers(self, cfg: ProviderConfig) -> dict[str, str]:
        headers: dict[str, str] = {}
        if cfg.type == "openai_compat" and cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"
        elif cfg.type == "anthropic":
            headers["anthropic-version"] = "2023-06-01"
            if cfg.api_key:
                headers["x-api-key"] = cfg.api_key
        elif cfg.type == "gemini" and cfg.api_key:
            headers["x-goog-api-key"] = cfg.api_key
        return headers

    def resolve_model(self, requested_model: str | None) -> str:
        """Resolve which model name to send to the active provider."""
        cfg = self.get_active_config()
        if cfg.type == "ollama":
            return requested_model or self.active_model or cfg.default_model
        if not requested_model or requested_model == "default":
            return self.active_model or cfg.default_model
        # Avoid forwarding local Ollama default tags when switched to a cloud provider.
        ollama_default = get_settings().default_model
        if requested_model == ollama_default or requested_model.startswith(
            ("qwen3.5", "qwen2.5", "codellama", "llava")
        ):
            return self.active_model or cfg.default_model
        return requested_model

    async def test_provider(self, provider_id: str) -> dict[str, Any]:
        """Check connectivity & latency for a provider."""
        cfg = self._providers.get(provider_id)
        if cfg is None:
            raise KeyError(f"Unknown provider '{provider_id}'")

        base = cfg.base_url.rstrip("/")
        url = f"{base}/api/tags" if cfg.type == "ollama" else f"{base}/models"
        headers = self._auth_headers(cfg)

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
                "error": _redact_secret(str(exc), cfg.api_key),
            }

    # ── Inference Adapters for Non-Ollama Providers ──

    async def list_remote_models(self, cfg: ProviderConfig | None = None) -> list[dict[str, Any]]:
        """List models from an OpenAI-compatible, Anthropic, or Gemini provider."""
        cfg = cfg or self.get_active_config()
        base = cfg.base_url.rstrip("/")
        headers = self._auth_headers(cfg)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(f"{base}/models", headers=headers)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError:
            return [{"name": cfg.default_model, "size": 0}]

        models: list[dict[str, Any]] = []
        if cfg.type == "gemini":
            for m in data.get("models", []):
                name = str(m.get("name", "")).removeprefix("models/")
                if name:
                    models.append({"name": name, "size": 0})
        else:
            for m in data.get("data", []):
                name = m.get("id") or m.get("name")
                if name:
                    models.append({"name": str(name), "size": 0})
        if not models:
            models.append({"name": cfg.default_model, "size": 0})
        return models

    async def generate_remote(
        self,
        model: str,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        stop: list[str] | None = None,
    ) -> dict[str, Any]:
        """Execute a non-streaming completion against the active non-Ollama provider."""
        cfg = self.get_active_config()
        resolved_model = self.resolve_model(model)
        base = cfg.base_url.rstrip("/")
        headers = {**self._auth_headers(cfg), "Content-Type": "application/json"}

        async with httpx.AsyncClient(timeout=60.0) as client:
            if cfg.type == "openai_compat":
                messages: list[dict[str, str]] = []
                if system:
                    messages.append({"role": "system", "content": system})
                messages.append({"role": "user", "content": prompt})
                body: dict[str, Any] = {
                    "model": resolved_model,
                    "messages": messages,
                    "temperature": temperature,
                    "stream": False,
                }
                if max_tokens:
                    body["max_tokens"] = max_tokens
                if stop:
                    body["stop"] = stop
                resp = await client.post(f"{base}/chat/completions", json=body, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
                return {"response": text, "model": resolved_model}

            if cfg.type == "anthropic":
                body = {
                    "model": resolved_model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": max_tokens or 1024,
                    "temperature": temperature,
                }
                if system:
                    body["system"] = system
                if stop:
                    body["stop_sequences"] = stop
                resp = await client.post(f"{base}/messages", json=body, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                blocks = data.get("content") or []
                text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
                return {"response": text, "model": resolved_model}

            if cfg.type == "gemini":
                body = {
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": temperature},
                }
                if system:
                    body["systemInstruction"] = {"parts": [{"text": system}]}
                if max_tokens:
                    body["generationConfig"]["maxOutputTokens"] = max_tokens
                if stop:
                    body["generationConfig"]["stopSequences"] = stop
                resp = await client.post(
                    f"{base}/models/{resolved_model}:generateContent",
                    json=body,
                    headers=headers,
                )
                resp.raise_for_status()
                data = resp.json()
                candidates = data.get("candidates") or []
                parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
                text = "".join(p.get("text", "") for p in parts)
                return {"response": text, "model": resolved_model}

        raise ValueError(f"Unsupported remote provider type: {cfg.type}")

    async def stream_remote(
        self,
        model: str,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> AsyncGenerator[str, None]:
        """Stream tokens from the active non-Ollama provider."""
        cfg = self.get_active_config()
        resolved_model = self.resolve_model(model)
        base = cfg.base_url.rstrip("/")
        headers = {**self._auth_headers(cfg), "Content-Type": "application/json"}

        if cfg.type != "openai_compat":
            result = await self.generate_remote(
                resolved_model,
                prompt,
                system=system,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            text = result.get("response", "")
            if text:
                yield text
            return

        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        body: dict[str, Any] = {
            "model": resolved_model,
            "messages": messages,
            "temperature": temperature,
            "stream": True,
        }
        if max_tokens:
            body["max_tokens"] = max_tokens

        async with httpx.AsyncClient(timeout=60.0) as client:
            async with client.stream(
                "POST", f"{base}/chat/completions", json=body, headers=headers
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        return
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                    token = delta.get("content")
                    if token:
                        yield token


_registry: ProviderRegistry | None = None


def get_provider_registry() -> ProviderRegistry:
    """Return the process-wide ProviderRegistry singleton."""
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry
