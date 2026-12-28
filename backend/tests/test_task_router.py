"""Unit tests for TaskRoutingRegistry, /v1/providers/routing, CLI commands, and OS bridge voice/thinking."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.api.v1 import providers as providers_route
from kimiko.services.provider_registry import ProviderConfig, ProviderRegistry
from kimiko.services.task_router import TASK_TYPES, TaskRouteRule, TaskRoutingRegistry


def _make_provider_registry(tmp_path: Path) -> ProviderRegistry:
    reg = ProviderRegistry(config_path=tmp_path / "providers.json")
    reg.upsert_provider(
        ProviderConfig(
            id="openrouter",
            name="OpenRouter",
            type="openai_compat",
            base_url="https://openrouter.ai/api/v1",
            default_model="openai/gpt-4o-mini",
            api_key="sk-or-test",
            enabled=True,
        )
    )
    reg.upsert_provider(
        ProviderConfig(
            id="groq",
            name="Groq",
            type="openai_compat",
            base_url="https://api.groq.com/openai/v1",
            default_model="llama-3.3-70b-versatile",
            api_key="gsk-test",
            enabled=True,
        )
    )
    return reg


def test_task_routing_set_resolve_counters_fallback_and_persist(tmp_path: Path, monkeypatch):
    reg = _make_provider_registry(tmp_path)
    monkeypatch.setattr("kimiko.services.task_router.get_provider_registry", lambda: reg)

    routing_path = tmp_path / "task_routing.json"
    router = TaskRoutingRegistry(config_path=routing_path)

    # Defaults to active provider when no rule exists
    default_res = router.resolve("chat", record=False)
    assert default_res["provider_id"] == "ollama"
    assert default_res["reason"] == "active_default"

    # Bind code -> openrouter with groq fallback
    router.set_rule(
        TaskRouteRule(
            task_type="code",
            provider_id="openrouter",
            model="anthropic/claude-3.5-sonnet",
            fallback_provider_id="groq",
            fallback_model="llama-3.3-70b-versatile",
        )
    )
    resolved = router.resolve("code", record=True)
    assert resolved["provider_id"] == "openrouter"
    assert resolved["model"] == "anthropic/claude-3.5-sonnet"
    assert resolved["reason"] == "task_rule"

    # Disable primary -> falls back to groq
    reg.upsert_provider(
        ProviderConfig(
            id="openrouter",
            name="OpenRouter",
            type="openai_compat",
            base_url="https://openrouter.ai/api/v1",
            default_model="openai/gpt-4o-mini",
            api_key="sk-or-test",
            enabled=False,
        )
    )
    fb_res = router.resolve("code", record=True)
    assert fb_res["provider_id"] == "groq"
    assert fb_res["reason"] == "task_fallback"

    # Reload from disk and verify counters and rule persisted
    reloaded = TaskRoutingRegistry(config_path=routing_path)
    listing = reloaded.list_routing()
    by_task = {r["task_type"]: r for r in listing["routes"]}
    assert set(by_task.keys()) == set(TASK_TYPES)
    assert by_task["code"]["calls"] == 2
    assert by_task["code"]["is_custom"] is True
    assert by_task["code"]["last_used_at"] is not None

    # Delete resets back to active default
    assert reloaded.delete_rule("code") is True
    assert reloaded.delete_rule("code") is False
    assert reloaded.resolve("code", record=False)["reason"] == "active_default"


def test_task_routing_rejects_unknown_or_disabled_provider(tmp_path: Path, monkeypatch):
    reg = _make_provider_registry(tmp_path)
    monkeypatch.setattr("kimiko.services.task_router.get_provider_registry", lambda: reg)
    router = TaskRoutingRegistry(config_path=tmp_path / "task_routing.json")

    with pytest.raises(KeyError):
        router.set_rule(TaskRouteRule(task_type="code", provider_id="nope", model="m"))

    reg.upsert_provider(
        ProviderConfig(
            id="groq",
            name="Groq",
            type="openai_compat",
            base_url="https://api.groq.com/openai/v1",
            default_model="llama-3.3-70b-versatile",
            api_key="gsk-test",
            enabled=False,
        )
    )
    with pytest.raises(ValueError):
        router.set_rule(TaskRouteRule(task_type="code", provider_id="groq", model="m"))


def test_providers_routing_api_endpoints(tmp_path: Path, monkeypatch):
    reg = _make_provider_registry(tmp_path)
    routing = TaskRoutingRegistry(config_path=tmp_path / "task_routing.json")
    monkeypatch.setattr("kimiko.services.task_router.get_provider_registry", lambda: reg)
    monkeypatch.setattr(providers_route, "get_provider_registry", lambda: reg)
    monkeypatch.setattr(providers_route, "get_task_routing_registry", lambda: routing)

    app = FastAPI()
    app.include_router(providers_route.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: {"role": "admin", "user_id": "u1"}
    app.dependency_overrides[rate_limit_middleware] = lambda: None
    client = TestClient(app)

    r0 = client.get("/v1/providers/routing")
    assert r0.status_code == 200
    assert len(r0.json()["routes"]) == len(TASK_TYPES)

    r1 = client.put(
        "/v1/providers/routing/swarm",
        json={"provider_id": "openrouter", "model": "openai/gpt-4o"},
    )
    assert r1.status_code == 200
    assert r1.json()["provider_id"] == "openrouter"

    r2 = client.post("/v1/providers/routing/resolve", json={"task_type": "swarm", "record": True})
    assert r2.status_code == 200
    assert r2.json()["model"] == "openai/gpt-4o"

    r3 = client.get("/v1/providers/routing")
    swarm_row = next(r for r in r3.json()["routes"] if r["task_type"] == "swarm")
    assert swarm_row["calls"] == 1

    r4 = client.delete("/v1/providers/routing/swarm")
    assert r4.status_code == 200
    assert r4.json()["reset"] is True


def test_cli_provider_and_routing_commands(monkeypatch):
    typer = pytest.importorskip("typer")
    from typer.testing import CliRunner

    from kimiko.interface import cli

    _ = typer
    runner = CliRunner()

    def _make_resp(data: dict, status_code: int = 200):
        resp = MagicMock()
        resp.status_code = status_code
        resp.json.return_value = data
        resp.text = json.dumps(data)
        return resp

    fake_client = MagicMock()
    fake_client.__enter__.return_value = fake_client
    fake_client.__exit__.return_value = None
    fake_client.get.side_effect = [
        _make_resp(
            {
                "active": {"provider_id": "ollama", "model": "qwen3.5:4b"},
                "providers": [
                    {
                        "id": "ollama",
                        "type": "ollama",
                        "default_model": "qwen3.5:4b",
                        "enabled": True,
                    }
                ],
            }
        ),
        _make_resp(
            {
                "routes": [
                    {
                        "task_type": "code",
                        "provider_id": "openrouter",
                        "model": "openai/gpt-4o-mini",
                        "calls": 3,
                        "is_custom": True,
                    }
                ]
            }
        ),
    ]
    fake_client.post.return_value = _make_resp(
        {"provider_id": "openrouter", "model": "openai/gpt-4o-mini"}
    )
    fake_client.put.return_value = _make_resp(
        {"task_type": "code", "provider_id": "openrouter", "model": "openai/gpt-4o-mini"}
    )
    monkeypatch.setattr("kimiko.interface.cli.httpx.Client", lambda **_kw: fake_client)

    res1 = runner.invoke(cli.app, ["providers"])
    assert res1.exit_code == 0
    assert "ACTIVE" in res1.output

    res2 = runner.invoke(cli.app, ["use-provider", "openrouter", "--model", "openai/gpt-4o-mini"])
    assert res2.exit_code == 0
    assert "openrouter" in res2.output

    res3 = runner.invoke(cli.app, ["routing"])
    assert res3.exit_code == 0
    assert "code" in res3.output
    assert "3" in res3.output

    res4 = runner.invoke(cli.app, ["route", "code", "openrouter", "openai/gpt-4o-mini"])
    assert res4.exit_code == 0
    assert "Routed" in res4.output


def test_os_bridge_thinking_and_voice_transcribe(monkeypatch):
    import io
    import sys
    import types

    for name in ("keyboard", "mss", "psutil", "pyperclip", "pygetwindow"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))

    pil = types.ModuleType("PIL")
    pil.Image = types.ModuleType("PIL.Image")
    monkeypatch.setitem(sys.modules, "PIL", pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", pil.Image)

    screen_context = types.ModuleType("kimiko.os.screen_context")
    screen_context.ScreenContextEngine = type("ScreenContextEngine", (), {})
    monkeypatch.setitem(sys.modules, "kimiko.os.screen_context", screen_context)

    automation = types.ModuleType("kimiko.os.automation_executor")
    automation.AutomationExecutor = type("AutomationExecutor", (), {})
    monkeypatch.setitem(sys.modules, "kimiko.os.automation_executor", automation)

    os_filesystem = types.ModuleType("kimiko.tools.os_filesystem")
    os_filesystem.OSFileSystem = type(
        "OSFileSystem", (), {"write_file": staticmethod(lambda *a: True)}
    )
    monkeypatch.setitem(sys.modules, "kimiko.tools.os_filesystem", os_filesystem)

    sys.modules.pop("kimiko.os.assistant", None)
    assistant = __import__("kimiko.os.assistant", fromlist=["assistant"])
    monkeypatch.setattr(assistant, "BRIDGE_TOKEN", "test-bridge-token")
    monkeypatch.setattr(assistant, "AGENT_TOKEN", "")
    monkeypatch.setattr(assistant, "UI_TOKEN", "")

    def _call(method: str, path: str, body: dict | None = None):
        handler = assistant.ContextServer.__new__(assistant.ContextServer)
        handler.path = path
        raw_body = json.dumps(body or {}).encode()
        handler.headers = {
            "X-Kimiko-Bridge-Token": "test-bridge-token",
            "Content-Length": str(len(raw_body)),
        }
        handler.rfile = io.BytesIO(raw_body)
        handler.wfile = io.BytesIO()
        handler.status = 0
        handler.send_response = lambda code: setattr(handler, "status", code)
        handler.send_header = lambda _k, _v: None
        handler.end_headers = lambda: None
        getattr(handler, f"do_{method}")()
        return handler.status, json.loads(handler.wfile.getvalue().decode())

    try:
        with assistant.STATE_LOCK:
            assistant.STATE["thinking"] = "Planning multi-agent swarm…"

        status, data = _call("GET", "/thinking")
        assert status == 200
        assert data["thinking"] == "Planning multi-agent swarm…"

        # Mock upstream Whisper transcribe call
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {"text": "hello from whisper", "status": "success"}
        fake_upstream = MagicMock()
        fake_upstream.post.return_value = fake_resp
        fake_upstream.__enter__.return_value = fake_upstream
        fake_upstream.__exit__.return_value = None
        monkeypatch.setattr(assistant.httpx, "Client", lambda **_kw: fake_upstream)

        audio_b64 = base64.b64encode(b"fake-audio-bytes").decode("ascii")
        vstatus, vdata = _call(
            "POST",
            "/voice/transcribe",
            {"audio_base64": f"data:audio/webm;base64,{audio_b64}", "mime_type": "audio/webm"},
        )
        assert vstatus == 200
        assert vdata["text"] == "hello from whisper"
        assert assistant.STATE["thinking"] == ""

        # Verify invalid base64 returns 400
        bad_status, _ = _call(
            "POST",
            "/voice/transcribe",
            {"audio_base64": "!!!not-base64!!!", "mime_type": "audio/webm"},
        )
        assert bad_status == 400

        # Verify call_kimiko routes swarm mode to /v1/agent/swarm/run with verify=True
        fake_swarm_resp = MagicMock()
        fake_swarm_resp.status_code = 200
        fake_swarm_resp.json.return_value = {"answer": "Swarm solved it"}
        fake_upstream.post.return_value = fake_swarm_resp
        mgr = assistant.HotkeyManager()
        mgr.call_kimiko("Design a 3D mug", mode="swarm")
        called_url = fake_upstream.post.call_args[0][0]
        called_payload = fake_upstream.post.call_args[1]["json"]
        assert called_url.endswith("/agent/swarm/run")
        assert called_payload["verify"] is True
        assert assistant.STATE["last_response"] == "Swarm solved it"
        assert assistant.STATE["thinking"] == ""
    finally:
        sys.modules.pop("kimiko.os.assistant", None)
