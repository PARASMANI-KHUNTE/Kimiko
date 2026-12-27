"""Kimiko configuration — Pydantic settings with environment-aware loading."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    PRODUCTION = "production"


class VRAMMode(StrEnum):
    """VRAM preset modes for GPU memory tuning."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Settings(BaseSettings):
    """Core settings loaded from environment variables prefixed with KIMIKO_."""

    model_config = SettingsConfigDict(
        env_prefix="KIMIKO_",
        env_file=(
            Path(__file__).resolve().parents[3] / ".env",
            ".env",
        ),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Environment ──
    env: Environment = Environment.DEVELOPMENT

    # ── API ──
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_secret_key: str = "change-me-in-production"
    api_debug: bool = False
    debug_prompt: bool = False

    # ── Ollama ──
    ollama_base_url: str = "http://127.0.0.1:11434"
    # Qwen 3.5 4B: multimodal, tool-capable, ~3.3 GB — fits a 6 GB GPU.
    default_model: str = "qwen3.5:4b"
    # EmbeddingGemma 2 (270M): 768-d, multilingual + code, ~304 MB.
    embedding_model: str = "embeddinggemma-2:270m"

    # ── Performance / caching ──
    # The Ollama model list is cheap but hits the network; cache it briefly.
    model_list_cache_ttl: float = 30.0
    # Query embeddings are deterministic, so repeated queries can be reused.
    embedding_cache_size: int = 512
    embedding_cache_ttl: float = 600.0
    # A second LLM call to verify grounding roughly doubles answer latency.
    # Off by default; enable for maximum factuality at the cost of speed.
    verify_grounding: bool = False
    # Echoing every SQL statement is very expensive and noisy; opt-in only.
    db_echo: bool = False
    # Create missing tables at startup and seed the local default user. Dev
    # convenience for an empty database; set false when Alembic owns the schema.
    auto_create_schema: bool = True

    # ── Redis ──
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"

    # ── PostgreSQL ──
    database_url: str = "postgresql+asyncpg://kimiko:kimiko@localhost:5432/kimiko"

    # ── Qdrant ──
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "memories"
    vector_size: int = 768

    # ── Memory ──
    session_ttl_seconds: int = 3600          # 1 hour
    summary_ttl_seconds: int = 86400         # 24 hours
    conversation_summary_threshold: int = 20

    # ── Rate Limiting ──
    rate_limit_rpm: int = 60
    rate_limit_agent_steps_per_hour: int = 200
    rate_limit_max_tokens_per_request: int = 16384
    audio_max_upload_bytes: int = 10 * 1024 * 1024
    document_max_upload_bytes: int = 25 * 1024 * 1024

    # ── Token Budgets ──
    max_context_tokens: int = 8192

    # ── Voice / Audio ──
    whisper_model_size: str = "base"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_idle_ttl_seconds: float = 300.0
    piper_model_path: str | None = None

    # ── OS Integration (Phase 7) ──
    os_bridge_url: str = "http://host.docker.internal:8001"
    os_bridge_token: str = ""
    os_hotkey: str = "ctrl+space"
    os_model: str = "qwen3.5:4b"  # Multimodal default; override in .env if needed
    os_screenshot_quality: int = 70
    os_screenshot_width: int = 1024
    os_enable_powershell: bool = False
    os_powershell_timeout: int = 300

    # ── VRAM Optimization ──
    vram_mode: VRAMMode = VRAMMode.MEDIUM
    model_idle_timeout: int = 600  # seconds before idle chat models unload (10m)
    context_safety_margin: float = 0.95  # fraction of context window before truncation
    compression_min_bytes: int = 2048  # threshold before gzip compression applies

    # ── Privacy & Localization ──
    analytics_consent: bool = False  # opt-in anonymous usage analytics only
    language: str = "en"  # default i18n locale

    # ── Modular Feature Flags ──
    enable_voice: bool = True
    enable_plugins: bool = True
    enable_mcp: bool = True
    enable_analytics: bool = True
    enable_swarm: bool = True
    enable_os_tools: bool = True
    plugin_state_path: str | None = None

    @field_validator("auto_create_schema")
    @classmethod
    def _disable_auto_create_schema_in_production(cls, value: bool, info) -> bool:
        if info.data.get("env") == Environment.PRODUCTION and value:
            # Alembic must be the only schema authority in production.
            return False
        return value

    @field_validator("api_secret_key")
    @classmethod
    def _reject_default_secret_in_production(cls, value: str, info) -> str:
        if info.data.get("env") == Environment.PRODUCTION and (
            not value or value.strip() in ("", "change-me-in-production")
        ):
            raise ValueError("KIMIKO_API_SECRET_KEY must be set to a unique non-empty value in production")
        return value

    @property
    def is_development(self) -> bool:
        return self.env == Environment.DEVELOPMENT

    @property
    def is_production(self) -> bool:
        return self.env == Environment.PRODUCTION


class DevelopmentSettings(Settings):
    """Development-specific overrides."""

    api_debug: bool = True


class ProductionSettings(Settings):
    """Production-specific overrides."""

    api_debug: bool = False


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance, auto-selecting environment class."""
    base = Settings()
    if base.is_production:
        return ProductionSettings()
    return DevelopmentSettings()
