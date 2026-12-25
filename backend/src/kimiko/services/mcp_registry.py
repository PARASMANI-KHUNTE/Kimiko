"""MCP (Model Context Protocol) server registry — configure, test, and persist MCP servers.

Supports:
- http: Streamable HTTP MCP servers
- sse: SSE-based remote MCP servers
- stdio: Local subprocess MCP servers (e.g., npx, uvx, python)
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

import httpx
import structlog
from pydantic import BaseModel, Field, model_validator

from kimiko.services.provider_registry import validate_base_url

logger = structlog.get_logger(__name__)

MCPTransport = Literal["http", "sse", "stdio"]


class MCPServerConfig(BaseModel):
    """Configuration for a single MCP server."""

    id: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(..., min_length=1, max_length=120)
    transport: MCPTransport
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    description: str = ""
    enabled: bool = True

    @model_validator(mode="after")
    def _validate_transport_fields(self) -> MCPServerConfig:
        if self.transport in ("http", "sse"):
            if not self.url or not self.url.strip():
                raise ValueError(f"url is required for '{self.transport}' MCP servers")
            self.url = validate_base_url(self.url)
        elif self.transport == "stdio":
            if not self.command or not self.command.strip():
                raise ValueError("command is required for 'stdio' MCP servers")
            self.command = self.command.strip()
        return self

    def to_public(self) -> dict[str, Any]:
        """Serialize server metadata without exposing raw header or env secrets."""
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "url": self.url,
            "header_keys": sorted(self.headers.keys()),
            "has_headers": bool(self.headers),
            "command": self.command,
            "args": self.args,
            "env_keys": sorted(self.env.keys()),
            "has_env": bool(self.env),
            "description": self.description,
            "enabled": self.enabled,
        }


class MCPRegistry:
    """In-memory + atomically JSON-persisted registry of MCP servers."""

    def __init__(self, config_path: Path | None = None) -> None:
        env_path = os.environ.get("KIMIKO_MCP_CONFIG_PATH")
        self.config_path = config_path or (
            Path(env_path) if env_path else Path.home() / ".kimiko" / "mcp_servers.json"
        )
        self._servers: dict[str, MCPServerConfig] = {}
        self._load_from_disk()

    def _load_from_disk(self) -> None:
        if not self.config_path.exists():
            return
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            for item in raw.get("servers", []):
                cfg = MCPServerConfig(**item)
                self._servers[cfg.id] = cfg
        except Exception as exc:
            logger.warning("mcp_config_load_failed", path=str(self.config_path), error=str(exc))

    def _save_to_disk(self) -> None:
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(
                {"servers": [s.model_dump() for s in self._servers.values()]},
                indent=2,
            )
            fd, tmp_name = tempfile.mkstemp(
                prefix=".mcp-", suffix=".tmp", dir=str(self.config_path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                if os.name != "nt":
                    os.chmod(tmp_name, stat.S_IRUSR | stat.S_IWUSR)
                os.replace(tmp_name, self.config_path)
            except Exception:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise
        except Exception as exc:
            logger.warning("mcp_config_save_failed", path=str(self.config_path), error=str(exc))

    def list_servers(self) -> list[dict[str, Any]]:
        """Return public views of all configured MCP servers."""
        return [s.to_public() for s in self._servers.values()]

    def get_server(self, server_id: str) -> MCPServerConfig | None:
        return self._servers.get(server_id)

    def upsert_server(self, cfg: MCPServerConfig) -> dict[str, Any]:
        """Add or update an MCP server, preserving omitted header/env secrets."""
        existing = self._servers.get(cfg.id)
        if existing is not None:
            merged_headers = {**existing.headers, **cfg.headers} if cfg.headers else dict(existing.headers)
            merged_env = {**existing.env, **cfg.env} if cfg.env else dict(existing.env)
            cfg = cfg.model_copy(update={"headers": merged_headers, "env": merged_env})
        self._servers[cfg.id] = cfg
        self._save_to_disk()
        logger.info("mcp_server_saved", server_id=cfg.id, transport=cfg.transport)
        return cfg.to_public()

    def toggle_server(self, server_id: str, enabled: bool | None = None) -> dict[str, Any]:
        """Enable or disable an MCP server."""
        cfg = self._servers.get(server_id)
        if cfg is None:
            raise KeyError(f"Unknown MCP server '{server_id}'")
        new_state = (not cfg.enabled) if enabled is None else enabled
        updated = cfg.model_copy(update={"enabled": new_state})
        self._servers[server_id] = updated
        self._save_to_disk()
        return updated.to_public()

    def delete_server(self, server_id: str) -> None:
        """Delete a configured MCP server."""
        if server_id not in self._servers:
            raise KeyError(f"Unknown MCP server '{server_id}'")
        del self._servers[server_id]
        self._save_to_disk()
        logger.info("mcp_server_deleted", server_id=server_id)

    async def test_server(self, server_id: str) -> dict[str, Any]:
        """Test remote MCP HTTP/SSE reachability or local stdio executable availability."""
        cfg = self._servers.get(server_id)
        if cfg is None:
            raise KeyError(f"Unknown MCP server '{server_id}'")

        start = time.monotonic()
        if cfg.transport == "stdio":
            resolved = shutil.which(cfg.command or "")
            latency_ms = round((time.monotonic() - start) * 1000, 1)
            ok = resolved is not None
            return {
                "server_id": server_id,
                "ok": ok,
                "status_code": None,
                "latency_ms": latency_ms,
                "detail": f"Found executable: {resolved}" if ok else f"Command '{cfg.command}' not found in PATH",
                "error": None if ok else f"Command '{cfg.command}' not found in PATH",
            }

        assert cfg.url is not None
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **cfg.headers,
        }
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "kimiko", "version": "0.1.0"},
            },
        }
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                if cfg.transport == "http":
                    resp = await client.post(cfg.url, json=init_payload, headers=headers)
                else:
                    resp = await client.get(cfg.url, headers=cfg.headers)
            latency_ms = round((time.monotonic() - start) * 1000, 1)
            ok = 200 <= resp.status_code < 300
            return {
                "server_id": server_id,
                "ok": ok,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "detail": "MCP server reachable" if ok else None,
                "error": None if ok else f"HTTP {resp.status_code}",
            }
        except httpx.HTTPError as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 1)
            return {
                "server_id": server_id,
                "ok": False,
                "status_code": None,
                "latency_ms": latency_ms,
                "detail": None,
                "error": str(exc),
            }


_registry: MCPRegistry | None = None


def get_mcp_registry() -> MCPRegistry:
    """Return the process-wide MCPRegistry singleton."""
    global _registry
    if _registry is None:
        _registry = MCPRegistry()
    return _registry
