"""Tests for runtime plugin toggles, hot-reload, and tool audit trail (issue #19)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.deps import get_orchestrator
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.v1 import agent as agent_routes
from kimiko.api.v1 import plugins as plugin_routes
from kimiko.plugins.manager import PluginManager
from kimiko.tools.base import BaseTool
from kimiko.tools.executor import ToolExecutor, redact_tool_args
from kimiko.tools.registry import ToolRegistry


def _write_sample_plugin(plugin_dir, tool_name: str = "ping") -> None:
    plugin_code = f"""
from kimiko.plugins.base import PluginBase
from kimiko.tools.base import BaseTool

class PingTool(BaseTool):
    def __init__(self):
        super().__init__(name="{tool_name}", description="ping", capabilities=["test"])
    @property
    def args_schema(self):
        return None
    async def run(self, **kwargs):
        return "pong"

class DemoPlugin(PluginBase):
    name = "demo"
    version = "1.0.0"
    author = "tester"
    description = "demo plugin"
    capabilities = ["test"]
    def initialize(self):
        pass
    def get_tools(self):
        return [PingTool()]
"""
    (plugin_dir / "demo_plugin.py").write_text(plugin_code, encoding="utf-8")


def test_plugin_manager_toggle_persists_and_reloads(tmp_path):
    _write_sample_plugin(tmp_path)
    registry = ToolRegistry()
    manager = PluginManager(registry=registry, plugin_dir=tmp_path)

    assert manager.load_plugins() == 1
    assert registry.get_tool("demo.ping") is not None

    disabled = manager.toggle_plugin("demo", enabled=False)
    assert disabled is not None
    assert disabled["enabled"] is False
    assert registry.get_tool("demo.ping") is None

    # A fresh manager reads .plugin_state.json and keeps the plugin disabled.
    fresh_registry = ToolRegistry()
    fresh_manager = PluginManager(registry=fresh_registry, plugin_dir=tmp_path)
    assert fresh_manager.load_plugins() == 1
    assert fresh_registry.get_tool("demo.ping") is None
    assert fresh_manager.list_plugins()[0]["enabled"] is False

    enabled = fresh_manager.toggle_plugin("demo", enabled=True)
    assert enabled is not None
    assert enabled["enabled"] is True
    assert fresh_registry.get_tool("demo.ping") is not None

    reloaded = fresh_manager.reload_plugins()
    assert len(reloaded) == 1
    assert fresh_registry.get_tool("demo.ping") is not None


def test_plugins_endpoints_toggle_and_reload(tmp_path):
    _write_sample_plugin(tmp_path)
    registry = ToolRegistry()
    manager = PluginManager(registry=registry, plugin_dir=tmp_path)
    manager.load_plugins()

    executor = ToolExecutor()
    app = FastAPI()
    app.include_router(plugin_routes.router)
    app.include_router(agent_routes.router)
    app.dependency_overrides[verify_api_key] = lambda: {"user_id": "default", "role": "admin"}
    app.dependency_overrides[get_orchestrator] = lambda: SimpleNamespace(
        plugin_manager=manager,
        agent_engine=SimpleNamespace(executor=executor),
    )

    with TestClient(app) as client:
        listed = client.get("/plugins")
        assert listed.status_code == 200
        assert listed.json()["plugins"][0]["enabled"] is True

        toggled = client.post("/plugins/demo/toggle", json={"enabled": False})
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False

        missing = client.post("/plugins/unknown/toggle", json={"enabled": True})
        assert missing.status_code == 404

        reloaded = client.post("/plugins/reload")
        assert reloaded.status_code == 200
        assert reloaded.json()["status"] == "reloaded"
        assert reloaded.json()["count"] == 1
        assert reloaded.json()["plugins"][0]["enabled"] is False

        activity = client.get("/agent/activity")
        assert activity.status_code == 200
        assert activity.json() == {"activity": []}

    app.dependency_overrides.clear()


@pytest.mark.asyncio()
async def test_tool_executor_redacts_args_and_records_audit_trail():
    redacted = redact_tool_args({"api_key": "sk-12345", "query": "x" * 250})
    assert redacted["api_key"] == "***REDACTED***"
    assert redacted["query"].endswith("...")
    assert len(redacted["query"]) == 203

    recorded = []

    async def recorder(entry):
        recorded.append(entry)

    class OkTool(BaseTool):
        def __init__(self):
            super().__init__(name="ok_tool", description="ok", capabilities=[])

        @property
        def args_schema(self):
            return None

        async def run(self, **kwargs):
            return "done"

    class FailTool(BaseTool):
        def __init__(self):
            super().__init__(name="fail_tool", description="fail", capabilities=[])

        @property
        def args_schema(self):
            return None

        async def run(self, **kwargs):
            raise RuntimeError("boom")

    executor = ToolExecutor(audit_recorder=recorder)
    assert await executor.execute(OkTool(), token="secret-value", item="a") == "done"
    assert "Error executing fail_tool" in await executor.execute(FailTool(), item="b")

    assert len(executor.audit_log) == 2
    assert len(recorded) == 2
    assert executor.audit_log[0]["status"] == "success"
    assert executor.audit_log[0]["arguments"]["token"] == "***REDACTED***"
    assert executor.audit_log[1]["status"] == "error"
    assert executor.audit_log[1]["error_preview"] == "boom"


def test_plugin_manager_reload_calls_shutdown(tmp_path):
    _write_sample_plugin(tmp_path)
    registry = ToolRegistry()
    manager = PluginManager(registry=registry, plugin_dir=tmp_path)
    assert manager.load_plugins() == 1

    calls = []
    plugin = manager.plugins["demo"]
    plugin.shutdown = lambda: calls.append("shutdown")

    manager.reload_plugins()
    assert calls == ["shutdown"]
