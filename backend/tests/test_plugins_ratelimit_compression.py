"""Unit tests for #119 (plugin perf), #120 (per-model rate limit), #121 (user plugin isolation), and #122 (gzip)."""

from __future__ import annotations

import zlib
from pathlib import Path

import pytest

from kimiko.api.middleware.rate_limit import get_model_rpm_limit
from kimiko.core.compression import accepts_gzip, gzip_async_stream, should_compress_payload
from kimiko.plugins.manager import PluginManager
from kimiko.plugins.perf import PluginPerfTracker
from kimiko.tools.registry import ToolRegistry


def test_plugin_perf_tracker_records_and_aggregates(tmp_path: Path):
    tracker = PluginPerfTracker(db_path=tmp_path / "perf.db")
    tracker.record("demo.fast", 10.0, memory_delta_kb=5.0, is_error=False)
    tracker.record("demo.fast", 20.0, memory_delta_kb=7.0, is_error=False)
    tracker.record("demo.slow", 120.0, memory_delta_kb=50.0, is_error=True)

    profiles = tracker.get_profiles()
    assert [p["plugin"] for p in profiles] == ["demo.slow", "demo.fast"]
    assert profiles[0]["error_rate"] == 1.0
    assert profiles[1]["avg_duration_ms"] == 15.0
    assert profiles[1]["calls"] == 2
    assert tracker.get_highest_memory(limit=1)[0]["plugin"] == "demo.slow"


def test_plugin_manager_isolates_user_overrides(tmp_path: Path, monkeypatch):
    plugin_code = """
from kimiko.plugins.base import PluginBase
from kimiko.tools.base import BaseTool

class PingTool(BaseTool):
    def __init__(self):
        super().__init__(name="ping", description="ping", capabilities=["test"])
    @property
    def args_schema(self):
        return None
    async def run(self, **kwargs):
        return "pong"

class DemoPlugin(PluginBase):
    name = "demo"
    version = "1.0.0"
    author = "tester"
    description = "demo"
    capabilities = ["test"]
    def initialize(self):
        pass
    def get_tools(self):
        return [PingTool()]
"""
    (tmp_path / "demo_plugin.py").write_text(plugin_code, encoding="utf-8")
    monkeypatch.setenv("KIMIKO_PLUGIN_STATE_PATH", str(tmp_path / "state.json"))

    manager = PluginManager(registry=ToolRegistry(), plugin_dir=tmp_path)
    assert manager.load_plugins() == 1

    manager.toggle_plugin("demo", enabled=False, user_id="user-a")
    assert manager.is_plugin_enabled("demo", user_id="user-a") is False
    assert manager.is_plugin_enabled("demo", user_id="user-b") is True
    assert manager.is_plugin_enabled("demo") is True

    # Reload persists per-user overrides cleanly
    fresh = PluginManager(registry=ToolRegistry(), plugin_dir=tmp_path)
    fresh.load_plugins()
    assert fresh.is_plugin_enabled("demo", user_id="user-a") is False
    assert fresh.is_plugin_enabled("demo", user_id="user-b") is True


def test_per_model_rpm_limit_scales_by_model_and_vram():
    fast = get_model_rpm_limit("qwen2.5-coder:3b", base_rpm=60, available_vram_gb=6.0)
    default_4b = get_model_rpm_limit("qwen3.5:4b", base_rpm=60, available_vram_gb=6.0)
    vision = get_model_rpm_limit("llava:7b-vision", base_rpm=60, available_vram_gb=6.0)
    low_vram = get_model_rpm_limit("qwen3.5:4b", base_rpm=60, available_vram_gb=1.5)

    assert fast > default_4b > low_vram
    assert default_4b > vision
    assert low_vram >= 1


@pytest.mark.asyncio()
async def test_gzip_async_stream_round_trips_and_checks_threshold():
    assert accepts_gzip("gzip, deflate, br") is True
    assert accepts_gzip("identity") is False
    assert should_compress_payload(b"a" * 2048, min_bytes=2048) is True
    assert should_compress_payload(b"a" * 100, min_bytes=2048) is False

    async def _gen():
        yield "data: " + ("hello " * 400) + "\n\n"
        yield "data: done\n\n"

    compressed = b"".join([chunk async for chunk in gzip_async_stream(_gen(), min_bytes=128)])
    decompressed = zlib.decompress(compressed, wbits=16 + zlib.MAX_WBITS).decode("utf-8")
    assert "hello " in decompressed
    assert "data: done" in decompressed
