"""Regression tests for unsafe upload temp paths (issue #6)."""

from __future__ import annotations

import os
import tempfile
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.deps import get_orchestrator
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.v1 import documents
from kimiko.memory.document_engine import DocumentEngine


class FakeDocumentEngine:
    def __init__(self):
        self.messages = []

    async def ingest(self, **kwargs):
        self.messages.append(kwargs)
        return {
            "status": "success",
            "document_name": kwargs.get("document_name", "unknown"),
            "chunks_indexed": 1,
        }


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(documents.router)
    engine = FakeDocumentEngine()
    app.dependency_overrides[verify_api_key] = lambda: {}
    app.dependency_overrides[get_orchestrator] = lambda: SimpleNamespace(
        document_engine=engine
    )
    with TestClient(app) as test_client:
        yield test_client, engine
    app.dependency_overrides.clear()


def test_client_filename_cannot_escape_temp_directory(client, tmp_path):
    test_client, engine = client
    sentinel = tmp_path / "kimiko_issue6_sentinel.txt"
    sentinel.write_text("untouched", encoding="utf-8")

    response = test_client.post(
        "/documents/upload",
        data={"user_id": "test-user"},
        files={"file": (str(sentinel), b"malicious content", "text/plain")},
    )

    assert response.status_code == 200
    assert sentinel.read_text(encoding="utf-8") == "untouched"

    upload = engine.messages[0]
    assert upload["path"].startswith(tempfile.gettempdir())
    assert os.path.basename(upload["path"]).startswith("kimiko-upload-")
    assert not os.path.exists(upload["path"]), "temp upload was not cleaned up"

    # The original filename is metadata, stripped of any path components.
    assert upload["document_name"] == "kimiko_issue6_sentinel.txt"
    assert response.json()["document_name"] == "kimiko_issue6_sentinel.txt"


def test_relative_traversal_filename_is_sanitized(client):
    test_client, engine = client

    response = test_client.post(
        "/documents/upload",
        data={"user_id": "test-user"},
        files={"file": ("../../config.txt", b"content", "text/plain")},
    )

    assert response.status_code == 200
    upload = engine.messages[0]
    assert upload["document_name"] == "config.txt"
    assert ".." not in os.path.basename(upload["path"])


def test_unsupported_extension_is_rejected(client):
    test_client, engine = client
    response = test_client.post(
        "/documents/upload",
        data={"user_id": "test-user"},
        files={"file": ("payload.exe", b"MZ", "application/octet-stream")},
    )
    assert response.status_code == 400
    assert engine.messages == []


@pytest.mark.asyncio()
async def test_ingest_uses_supplied_display_name(tmp_path):
    class FakeSemanticMemory:
        async def index_many(self, **kwargs):
            return ["point-1"]

    engine = DocumentEngine(semantic_memory=FakeSemanticMemory())
    path = tmp_path / "kimiko-upload-abcd.txt"
    path.write_text("hello world", encoding="utf-8")

    result = await engine.ingest(
        path=str(path),
        user_id="test-user",
        document_name="../../config.txt",
    )

    assert result["document_name"] == "../../config.txt"
