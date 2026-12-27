"""Model Scheduler — Manages VRAM allocation for robust multimodal interactions."""

from __future__ import annotations

from typing import Any

import httpx
import structlog

from kimiko.config import get_settings

logger = structlog.get_logger(__name__)


def _matches_model_name(available_name: str, requested_name: str) -> bool:
    """Match exact Ollama model tags as well as bare model names (e.g. ``qwen3.5``)."""
    if available_name == requested_name:
        return True
    if ":" not in requested_name and available_name.split(":", 1)[0] == requested_name:
        return True
    return False


class ModelScheduler:
    """Manages Ollama model lifecycles to prevent VRAM overflow on constrained hardware.

    Specifically handles the transient lifetimes of perception models (Vision, Whisper)
    while keeping the primary Agent reasoning model (Chat) persistent in memory.
    """

    def __init__(self, ollama_service: Any | None = None) -> None:
        self.settings = get_settings()
        raw_base = self.settings.ollama_base_url.rstrip("/")
        if raw_base.endswith("/api/generate"):
            raw_base = raw_base[: -len("/api/generate")]
        self.base_url = raw_base
        self.api_url = f"{self.base_url}/api/generate"
        self._ollama_service = ollama_service

        # Configured lifecycles. Chat follows KIMIKO_MODEL_IDLE_TIMEOUT (default 10m);
        # perception models unload quickly to free VRAM.
        idle_seconds = max(0, int(getattr(self.settings, "model_idle_timeout", 600)))
        chat_keep_alive = f"{idle_seconds}s" if idle_seconds > 0 else "0s"
        self.schedules = {
            "chat": chat_keep_alive,
            "vision": "30s",    # Unload immediately after processing image.
            "whisper": "30s",   # Unload immediately after transcribing audio.
        }

    def _resolve_ollama_service(self) -> Any | None:
        if self._ollama_service is not None:
            return self._ollama_service
        try:
            from kimiko.services.llm import OllamaService, get_llm_service

            svc = get_llm_service()
            if isinstance(svc, OllamaService):
                return svc
            inner = getattr(svc, "_ollama", None)
            if isinstance(inner, OllamaService):
                return inner
        except Exception:
            return None
        return None

    async def _post_keep_alive(self, client: Any, model_name: str, keep_alive: str) -> None:
        payload = {
            "model": model_name,
            "prompt": "",
            "stream": False,
            "keep_alive": keep_alive,
        }
        try:
            res = await client.post("/api/generate", json=payload)
            res.raise_for_status()
            logger.debug("model_keep_alive_set", model=model_name, keep_alive=keep_alive)
        except Exception as exc:
            logger.warning("failed_to_set_keep_alive", model=model_name, error=str(exc))

    async def _configure_keep_alive(self, model_name: str, keep_alive: str) -> None:
        """Validate model existence and apply keep_alive without generating tokens."""
        from kimiko.services.provider_registry import get_provider_registry

        if get_provider_registry().get_active_config().type != "ollama":
            return

        ollama = self._resolve_ollama_service()
        if ollama is not None:
            try:
                models = await ollama.list_models()
                model_exists = any(
                    _matches_model_name(str(m.get("name", "")), model_name)
                    for m in models
                )
            except Exception as exc:
                logger.warning(
                    "failed_to_check_model_existence",
                    model=model_name,
                    error=str(exc),
                )
                return

            if not model_exists:
                logger.warning(
                    "model_not_found_in_ollama",
                    model=model_name,
                    message=f"Model '{model_name}' not found. Run: ollama pull {model_name}",
                )
                from kimiko.services.llm import ModelNotAvailableError

                raise ModelNotAvailableError(
                    f"Model '{model_name}' is not available in Ollama. "
                    f"Please run `ollama pull {model_name}` first."
                )

            await self._post_keep_alive(ollama._client, model_name, keep_alive)
            return

        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            try:
                resp = await client.get("/api/tags", timeout=5.0)
                if resp.status_code != 200:
                    logger.warning(
                        "ollama_tags_non_200",
                        model=model_name,
                        status_code=resp.status_code,
                    )
                    return
                models = resp.json().get("models", [])
                model_exists = any(
                    _matches_model_name(str(m.get("name", "")), model_name)
                    for m in models
                )
            except Exception as exc:
                logger.error(
                    "failed_to_check_model_existence",
                    model=model_name,
                    error=str(exc),
                )
                return

            if not model_exists:
                logger.warning(
                    "model_not_found_in_ollama",
                    model=model_name,
                    message=f"Model '{model_name}' not found. Run: ollama pull {model_name}",
                )
                from kimiko.services.llm import ModelNotAvailableError

                raise ModelNotAvailableError(
                    f"Model '{model_name}' is not available in Ollama. "
                    f"Please run `ollama pull {model_name}` first."
                )

            await self._post_keep_alive(client, model_name, keep_alive)

    async def schedule_chat(self, model_name: str) -> None:
        """Prioritize the main LLM to keep reasoning quick."""
        await self._configure_keep_alive(model_name, self.schedules["chat"])

    async def schedule_vision(self, vision_model: str) -> None:
        """Warm up the vision model for brief multimodal parsing."""
        await self._configure_keep_alive(vision_model, self.schedules["vision"])

    async def schedule_stt(self, stt_model: str) -> None:
        """Warm up the STT model for transcription."""
        await self._configure_keep_alive(stt_model, self.schedules["whisper"])

    async def release_model(self, model_name: str) -> None:
        """Immediately flush a model from GPU memory."""
        await self._configure_keep_alive(model_name, "0s")
        logger.info("model_unloaded", model=model_name)
