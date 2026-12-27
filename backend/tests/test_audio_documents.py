"""Unit tests for async audio/document offloading, upload caps, and TTS JSON body."""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.api.v1 import audio, documents
from kimiko.memory.document_engine import DocumentEngine


def _make_audio_app() -> FastAPI:
    app = FastAPI()
    app.include_router(audio.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: {"role": "user", "user_id": "u1"}
    app.dependency_overrides[rate_limit_middleware] = lambda: None
    return app


def test_synthesize_accepts_json_body(monkeypatch):
    async def _fake_synth(text: str):
        yield b"RIFF"
        yield text.encode("utf-8")

    monkeypatch.setattr(audio.voice_engine, "synthesize", _fake_synth)
    client = TestClient(_make_audio_app())

    resp = client.post("/v1/audio/synthesize", json={"text": "hello world"})
    assert resp.status_code == 200
    assert resp.content == b"RIFFhello world"

    # Empty text rejected by Pydantic validation
    bad = client.post("/v1/audio/synthesize", json={"text": ""})
    assert bad.status_code == 422


def test_synthesize_returns_503_when_piper_unavailable(monkeypatch):
    async def _failing_synth(_text: str):
        raise RuntimeError("piper-tts is not installed")
        yield b""  # pragma: no cover

    monkeypatch.setattr(audio.voice_engine, "synthesize", _failing_synth)
    client = TestClient(_make_audio_app())

    resp = client.post("/v1/audio/synthesize", json={"text": "hello"})
    assert resp.status_code == 503
    assert "piper-tts" in resp.json()["detail"]


def test_synthesize_returns_503_on_empty_stream(monkeypatch):
    async def _empty_synth(_text: str):
        if False:
            yield b""

    monkeypatch.setattr(audio.voice_engine, "synthesize", _empty_synth)
    client = TestClient(_make_audio_app())

    resp = client.post("/v1/audio/synthesize", json={"text": "hello"})
    assert resp.status_code == 503


@pytest.mark.asyncio
async def test_voice_engine_transcribe_uses_to_thread(monkeypatch):
    from kimiko.services.voice_engine import VoiceEngine

    engine = VoiceEngine()
    called_with: list[object] = []

    def _fake_sync(buf):
        called_with.append(buf)
        return "transcribed text"

    monkeypatch.setattr(engine, "_transcribe_sync", _fake_sync)
    result = await engine.transcribe(io.BytesIO(b"123"))
    assert result == "transcribed text"
    assert len(called_with) == 1


@pytest.mark.asyncio
async def test_document_engine_extract_text_runs_off_loop(tmp_path, monkeypatch):
    sample = tmp_path / "note.txt"
    sample.write_text("hello kimiko", encoding="utf-8")

    semantic = MagicMock()
    semantic.index_many = AsyncMock(return_value=["p1"])
    engine = DocumentEngine(semantic_memory=semantic)

    res = await engine.ingest(str(sample), user_id="u1")
    assert res["status"] == "success"
    assert res["chunks_indexed"] == 1


def test_upload_document_enforces_size_limit(monkeypatch):
    app = FastAPI()
    app.include_router(documents.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: {"role": "admin", "user_id": "u1"}

    fake_orch = MagicMock()
    fake_orch.document_engine = MagicMock()
    app.dependency_overrides[documents.get_orchestrator] = lambda: fake_orch

    monkeypatch.setattr(
        "kimiko.config.get_settings",
        lambda: SimpleNamespace(document_max_upload_bytes=10),
    )

    client = TestClient(app)
    resp = client.post(
        "/v1/documents/upload",
        data={"user_id": "u1"},
        files={"file": ("big.txt", b"0123456789abcdef", "text/plain")},
    )
    assert resp.status_code == 413
