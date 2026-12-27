"""Tests for shared contracts, feature manifest gating, atomic JSON store, and bug fixes."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fastapi import APIRouter
from pydantic import BaseModel, Field

from kimiko.agents.roles import ScopedToolRegistry, get_role_spec
from kimiko.config import Environment, Settings
from kimiko.contracts import ToolRegistryProtocol
from kimiko.core.json_store import load_json_file, save_json_atomic
from kimiko.core.paths import is_path_within_roots
from kimiko.features import FEATURE_MANIFEST, mount_feature_routers
from kimiko.services.llm import DynamicLLMService
from kimiko.tools.base import BaseTool
from kimiko.tools.executor import ToolExecutor
from kimiko.tools.registry import ToolRegistry


def test_tool_registry_and_scoped_view_satisfy_protocol():
    reg = ToolRegistry()
    scoped = ScopedToolRegistry(reg, get_role_spec("researcher"))
    assert isinstance(reg, ToolRegistryProtocol)
    assert isinstance(scoped, ToolRegistryProtocol)


def test_is_path_within_roots_blocks_escape_and_empty_roots(tmp_path: Path):
    allowed = tmp_path / "safe"
    allowed.mkdir()
    sibling = tmp_path / "safe_other"
    sibling.mkdir()
    inside = allowed / "ok.txt"
    inside.write_text("ok", encoding="utf-8")

    assert is_path_within_roots(str(inside), [str(allowed)]) is True
    assert is_path_within_roots(str(sibling / "x.txt"), [str(allowed)]) is False
    assert is_path_within_roots(str(inside), []) is False
    assert is_path_within_roots("", [str(allowed)]) is False


def test_json_store_round_trips_atomically(tmp_path: Path):
    target = tmp_path / "nested" / "cfg.json"
    assert load_json_file(target) is None
    assert save_json_atomic(target, {"a": 1, "b": "two"}, prefix=".test-") is True
    assert load_json_file(target) == {"a": 1, "b": "two"}


def test_feature_manifest_mounts_only_enabled_routers():
    cfg = Settings(
        env=Environment.DEVELOPMENT,
        enable_voice=False,
        enable_plugins=False,
        enable_mcp=False,
        enable_analytics=False,
    )
    router = APIRouter(prefix="/v1")
    mounted = mount_feature_routers(router, settings=cfg, manifest=FEATURE_MANIFEST)
    assert "chat" in mounted
    assert "agent" in mounted
    assert "providers" in mounted
    assert "audio" not in mounted
    assert "plugins" not in mounted
    assert "mcp" not in mounted
    assert "analytics" not in mounted


def test_dynamic_llm_is_model_loaded_is_async():
    assert inspect.iscoroutinefunction(DynamicLLMService.is_model_loaded)


@pytest.mark.asyncio()
async def test_tool_executor_forwards_validated_pydantic_defaults():
    class _Args(BaseModel):
        query: str
        limit: int = Field(default=7)

    received = {}

    class _Tool(BaseTool):
        def __init__(self) -> None:
            super().__init__(name="default_tool", description="t", capabilities=[])

        @property
        def args_schema(self):
            return _Args

        async def run(self, query: str, limit: int) -> str:
            received["query"] = query
            received["limit"] = limit
            return f"{query}:{limit}"

    out = await ToolExecutor().execute(_Tool(), query="hello")
    assert out == "hello:7"
    assert received == {"query": "hello", "limit": 7}
