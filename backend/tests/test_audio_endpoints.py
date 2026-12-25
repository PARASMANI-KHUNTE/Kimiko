"""Security regressions for audio endpoints (issue #14)."""

from __future__ import annotations

import importlib
import sys
import types
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from kimiko.api.middleware import auth as auth_module
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware


@pytest.fixture()
def audio(monkeypatch):
    """Import the audio router without the optional Whisper dependency."""
    voice_engine_module = types.ModuleType("kimiko.services.voice_engine")

    class FakeVoiceEngine:
        async def transcribe(self, stream):
            return "hello from whisper"

        async def synthesize(self, text):
            yield b"RIFF-wav"

    voice_engine_module.VoiceEngine = FakeVoiceEngine
    monkeypatch.setitem(sys.modules, "kimiko.services.voice_engine", voice_engine_module)
    sys.modules.pop("kimiko.api.v1.audio", None)
    module = importlib.import_module("kimiko.api.v1.audio")
    yield module
    sys.modules.pop("kimiko.api.v1.audio", None)


@pytest.fixture()
def client(audio, monkeypatch):
    monkeypatch.setattr(
        auth_module,
        "get_settings",
        lambda: SimpleNamespace(is_development=False, api_secret_key="test-master-key"),
    )

    app = FastAPI()
    app.include_router(audio.router)
    app.dependency_overrides[rate_limit_middleware] = lambda: None
    with TestClient(app) as test_client:
        yield test_client, audio
    app.dependency_overrides.clear()


def test_audio_endpoints_require_api_key(client):
    test_client, _ = client
    headers = {"Authorization": "Bearer test-master-key"}

    unauthenticated = test_client.post(
        "/audio/synthesize", params={"text": "hello"}
    )
    assert unauthenticated.status_code == 401

    for path, kwargs in (
        ("/audio/synthesize", {"params": {"text": "hello"}}),
        (
            "/audio/transcribe",
            {"files": {"file": ("tone.wav", b"audio", "audio/wav")}},
        ),
    ):
        response = test_client.post(path, headers=headers, **kwargs)
        assert response.status_code == 200


@pytest.mark.asyncio()
async def test_missing_content_type_does_not_crash(audio):
    class UploadWithoutContentType:
        content_type = None

        def __init__(self):
            self.consumed = False

        async def read(self, size=-1):
            if self.consumed:
                return b""
            self.consumed = True
            return b"audio-data"

        async def close(self):
            return None

    with pytest.raises(HTTPException) as exc:
        await audio.transcribe_audio(
            file=UploadWithoutContentType(), _auth={}, _rate=None
        )
    assert exc.value.status_code == 400


def test_transcribe_rejects_oversized_upload(client, monkeypatch):
    test_client, audio = client
    monkeypatch.setattr(
        audio,
        "get_settings",
        lambda: SimpleNamespace(audio_max_upload_bytes=4),
    )
    response = test_client.post(
        "/audio/transcribe",
        headers={"Authorization": "Bearer test-master-key"},
        files={"file": ("tone.wav", b"0123456789", "audio/wav")},
    )
    assert response.status_code == 413


def test_rate_limit_dependency_is_wired(audio):
    import inspect

    transcribe = inspect.signature(audio.transcribe_audio).parameters
    synthesize = inspect.signature(audio.synthesize_speech).parameters
    assert transcribe["_auth"].default.dependency is verify_api_key
    assert synthesize["_auth"].default.dependency is verify_api_key
    assert transcribe["_rate"].default.dependency is rate_limit_middleware
    assert synthesize["_rate"].default.dependency is rate_limit_middleware
