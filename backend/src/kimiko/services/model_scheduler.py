"""Model Scheduler — Manages VRAM allocation for robust multimodal interactions."""

from __future__ import annotations

import httpx
import structlog

from kimiko.config import get_settings

logger = structlog.get_logger(__name__)


class ModelScheduler:
    """Manages Ollama model lifecycles to prevent VRAM overflow on constrained hardware.

    Specifically handles the transient lifetimes of perception models (Vision, Whisper)
    while keeping the primary Agent reasoning model (Chat) persistent in memory.
    """

    def __init__(self) -> None:
        self.settings = get_settings()
        raw_base = self.settings.ollama_base_url.rstrip("/")
        if raw_base.endswith("/api/generate"):
            raw_base = raw_base[: -len("/api/generate")]
        self.base_url = raw_base
        self.api_url = f"{self.base_url}/api/generate"

        # Configured lifecycles. Perception models unload quickly to free VRAM.
        self.schedules = {
            "chat": "5m",       # Chat stays hot for fluid conversation.
            "vision": "30s",    # Unload immediately after processing image.
            "whisper": "30s",   # Unload immediately after transcribing audio.
        }

    async def _configure_keep_alive(self, model_name: str, keep_alive: str) -> None:
        """Validate model existence and apply keep_alive without generating tokens."""
        from kimiko.services.provider_registry import get_provider_registry

        if get_provider_registry().get_active_config().type != "ollama":
            return

        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            try:
                resp = await client.get("/api/tags", timeout=5.0)
                if resp.status_code == 200:
                    models = resp.json().get("models", [])
                    model_exists = any(m.get("name") == model_name for m in models)
                else:
                    model_exists = False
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
