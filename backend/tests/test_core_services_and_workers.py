"""Unit tests for ModelScheduler, OllamaService, ModelRouter, ContextBuilder, Memory, and Workers."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import httpx
import pytest

from kimiko.core.context_builder import ContextBuilder
from kimiko.core.model_router import ModelRouter
from kimiko.memory.short_term import ShortTermMemory
from kimiko.models.schemas import Intent, Message, RetrievalResult, Role
from kimiko.services.llm import (
    LLMServiceError,
    ModelNotAvailableError,
    OllamaService,
    _is_vision_model_name,
)
from kimiko.services.model_scheduler import ModelScheduler


class TestModelScheduler:
    async def test_schedule_chat_checks_tags_and_sets_keep_alive(self):
        scheduler = ModelScheduler()
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = False
        mock_client.get.return_value = httpx.Response(
            200,
            json={"models": [{"name": "qwen3.5:4b"}]},
            request=httpx.Request("GET", "http://127.0.0.1:11434/api/tags"),
        )
        mock_client.post.return_value = httpx.Response(
            200,
            json={"done": True},
            request=httpx.Request("POST", "http://127.0.0.1:11434/api/generate"),
        )

        with patch("kimiko.services.model_scheduler.httpx.AsyncClient", return_value=mock_client):
            await scheduler.schedule_chat("qwen3.5:4b")

        mock_client.get.assert_awaited_once_with("/api/tags", timeout=5.0)
        mock_client.post.assert_awaited_once()
        posted = mock_client.post.call_args.kwargs["json"]
        assert posted["model"] == "qwen3.5:4b"
        assert posted["keep_alive"] == "600s"

    async def test_schedule_vision_raises_when_model_missing(self):
        scheduler = ModelScheduler()
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = False
        mock_client.get.return_value = httpx.Response(
            200,
            json={"models": [{"name": "other:latest"}]},
            request=httpx.Request("GET", "http://127.0.0.1:11434/api/tags"),
        )

        with (
            patch("kimiko.services.model_scheduler.httpx.AsyncClient", return_value=mock_client),
            pytest.raises(ModelNotAvailableError),
        ):
            await scheduler.schedule_vision("llava:latest")


class TestOllamaService:
    def test_vision_model_detection(self):
        assert _is_vision_model_name("qwen3.5:4b") is True
        assert _is_vision_model_name("llava:13b") is True
        assert _is_vision_model_name("llama3.2") is False

    async def test_generate_success_and_non_vision_image_omission(self):
        svc = OllamaService(base_url="http://127.0.0.1:11434")
        mock_resp = httpx.Response(
            200,
            json={"response": "Hello!", "eval_count": 5},
            request=httpx.Request("POST", "http://127.0.0.1:11434/api/generate"),
        )
        svc._client.post = AsyncMock(return_value=mock_resp)

        data = await svc.generate("llama3.2", "Hi", images=["base64img"])
        assert data["response"] == "Hello!"
        sent_payload = svc._client.post.call_args.kwargs["json"]
        assert "images" not in sent_payload
        await svc.close()

    async def test_generate_404_raises_model_not_available(self):
        svc = OllamaService(base_url="http://127.0.0.1:11434")
        req = httpx.Request("POST", "http://127.0.0.1:11434/api/generate")
        svc._client.post = AsyncMock(return_value=httpx.Response(404, request=req))

        with pytest.raises(ModelNotAvailableError):
            await svc.generate("missing-model", "Hi")
        await svc.close()

    async def test_generate_500_raises_llm_service_error(self):
        svc = OllamaService(base_url="http://127.0.0.1:11434")
        req = httpx.Request("POST", "http://127.0.0.1:11434/api/generate")
        svc._client.post = AsyncMock(return_value=httpx.Response(500, request=req))

        with pytest.raises(LLMServiceError):
            await svc.generate("qwen3.5:4b", "Hi")
        await svc.close()


class TestModelRouter:
    async def test_route_prefers_available_user_model_and_falls_back(self):
        router = ModelRouter()
        mock_llm = MagicMock()
        mock_llm.is_available = AsyncMock(side_effect=lambda m: m == "qwen3.5:9b")
        mock_llm.is_model_loaded = AsyncMock(return_value=True)

        with patch("kimiko.core.model_router.get_llm_service", return_value=mock_llm):
            chosen = await router.route(Intent.CODE, preferred_model="qwen3.5:9b")
            assert chosen == "qwen3.5:9b"

            fallback = await router.route(Intent.CHAT, preferred_model="missing-model")
            assert fallback == "qwen3.5:4b"


class TestContextBuilder:
    def test_build_includes_facts_memories_history_and_question(self):
        builder = ContextBuilder()
        retrieval_results = [
            RetrievalResult(
                id="f1",
                text="User prefers Python and FastAPI.",
                score=0.95,
                source="user_facts",
            ),
            RetrievalResult(
                id="m1",
                text="Discussed Qdrant vector indexes.",
                score=0.88,
                source="memory",
            ),
        ]
        history = [
            Message(role=Role.USER, content="Hi Kimiko"),
            Message(role=Role.ASSISTANT, content="Hello!"),
        ]

        built = builder.build(
            user_message="What stack do I prefer?",
            model="qwen3.5:4b",
            retrieval_results=retrieval_results,
            conversation_history=history,
        )
        assert "User prefers Python and FastAPI." in built["prompt"]
        assert "Discussed Qdrant vector indexes." in built["prompt"]
        assert "What stack do I prefer?" in built["prompt"]
        assert "Kimiko" in built["system"]


class TestShortTermMemory:
    async def test_add_get_messages_and_owner_with_fakeredis(self):
        fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        stm = ShortTermMemory()

        with patch("kimiko.memory.short_term.get_redis", return_value=fake_redis):
            length = await stm.add_message(
                "sess-1",
                Message(role=Role.USER, content="Remember this"),
                user_id="user-123",
            )
            assert length == 1
            owner = await stm.get_session_owner("sess-1")
            assert owner == "user-123"

            msgs = await stm.get_messages("sess-1")
            assert len(msgs) == 1
            assert msgs[0].content == "Remember this"

            raw = await fake_redis.lrange("session:sess-1:messages", 0, -1)
            assert json.loads(raw[0])["role"] == "user"

        await fake_redis.aclose()


class TestWorkers:
    def test_async_runner_reuses_loop_and_closes_cleanly(self):
        import importlib.util
        from pathlib import Path

        runner_path = (
            Path(__file__).resolve().parents[1] / "src" / "kimiko" / "workers" / "async_runner.py"
        )
        spec = importlib.util.spec_from_file_location("kimiko_async_runner", runner_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        async def _sample():
            return 42

        try:
            assert mod.run_async(_sample()) == 42
            assert mod.run_async(_sample()) == 42
        finally:
            mod.close_loop()

    def test_celery_worker_modules_importable(self):
        pytest.importorskip("celery")
        from kimiko.workers import celery_app, embedding_worker, fact_worker, memory_worker

        assert celery_app is not None
        assert hasattr(embedding_worker, "embed_and_index")
        assert hasattr(fact_worker, "extract_user_facts")
        assert hasattr(memory_worker, "summarize_conversation")
        assert hasattr(memory_worker, "cleanup_expired_sessions")


class TestVisionEngine:
    def test_validate_and_preprocess_converts_rgba_png_to_jpeg(self):
        import base64
        import io

        from PIL import Image

        from kimiko.services.vision_engine import VisionEngine

        buf = io.BytesIO()
        Image.new("RGBA", (64, 64), (255, 0, 0, 128)).save(buf, format="PNG")
        b64 = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("utf-8")

        engine = VisionEngine()
        out_b64 = engine.validate_and_preprocess(b64)
        out_img = Image.open(io.BytesIO(base64.b64decode(out_b64)))
        assert out_img.format == "JPEG"
        assert out_img.mode == "RGB"
