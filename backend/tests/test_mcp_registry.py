"""Unit tests for MCPRegistry and /v1/mcp API endpoints."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.api.v1 import mcp as mcp_route
from kimiko.services.mcp_registry import MCPRegistry, MCPServerConfig


def test_mcp_config_validates_ssrf_and_transport():
    with pytest.raises(ValueError):
        MCPServerConfig(
            id="bad-http",
            name="Bad",
            transport="http",
            url="http://169.254.169.254/latest/meta-data",
        )
    with pytest.raises(ValueError):
        MCPServerConfig(id="no-cmd", name="NoCmd", transport="stdio")


def test_mcp_registry_crud_redaction_and_persist(tmp_path: Path):
    path = tmp_path / "mcp_servers.json"
    reg = MCPRegistry(config_path=path)

    pub = reg.upsert_server(
        MCPServerConfig(
            id="github",
            name="GitHub MCP",
            transport="stdio",
            command="npx",
            args=["-y", "@modelcontextprotocol/server-github"],
            env={"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp-secret"},
        )
    )
    assert pub["has_env"] is True
    assert pub["env_keys"] == ["GITHUB_PERSONAL_ACCESS_TOKEN"]
    assert "env" not in pub

    # Reload from disk preserves secrets
    reloaded = MCPRegistry(config_path=path)
    assert reloaded.get_server("github").env["GITHUB_PERSONAL_ACCESS_TOKEN"] == "ghp-secret"

    # Toggle & delete
    toggled = reloaded.toggle_server("github", enabled=False)
    assert toggled["enabled"] is False
    reloaded.delete_server("github")
    assert reloaded.list_servers() == []


@pytest.mark.asyncio
async def test_mcp_test_http_and_stdio(tmp_path: Path, monkeypatch):
    reg = MCPRegistry(config_path=tmp_path / "mcp_servers.json")
    reg.upsert_server(
        MCPServerConfig(
            id="remote",
            name="Remote",
            transport="http",
            url="https://mcp.example.com/mcp",
        )
    )
    reg.upsert_server(
        MCPServerConfig(
            id="local",
            name="Local",
            transport="stdio",
            command="definitely-not-a-real-binary-xyz",
        )
    )

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_client = AsyncMock()
    fake_client.post.return_value = fake_resp
    fake_client.__aenter__.return_value = fake_client
    fake_client.__aexit__.return_value = None
    monkeypatch.setattr("httpx.AsyncClient", lambda **_kw: fake_client)

    http_res = await reg.test_server("remote")
    assert http_res["ok"] is True

    stdio_res = await reg.test_server("local")
    assert stdio_res["ok"] is False


def test_mcp_api_endpoints(tmp_path: Path, monkeypatch):
    reg = MCPRegistry(config_path=tmp_path / "mcp_servers.json")
    monkeypatch.setattr(mcp_route, "get_mcp_registry", lambda: reg)

    app = FastAPI()
    app.include_router(mcp_route.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: {"role": "admin", "user_id": "u1"}
    app.dependency_overrides[rate_limit_middleware] = lambda: None

    client = TestClient(app)

    assert client.get("/v1/mcp").json() == {"servers": []}
    assert (
        client.put(
            "/v1/mcp/bad$id!",
            json={"name": "Bad", "transport": "stdio", "command": "npx"},
        ).status_code
        == 422
    )
    created = client.put(
        "/v1/mcp/fetch",
        json={
            "name": "Fetch",
            "transport": "stdio",
            "command": "uvx",
            "args": ["mcp-server-fetch"],
        },
    )
    assert created.status_code == 200
    assert created.json()["id"] == "fetch"
    assert client.post("/v1/mcp/fetch/toggle", json={"enabled": False}).json()["enabled"] is False
    assert client.delete("/v1/mcp/fetch").status_code == 200
