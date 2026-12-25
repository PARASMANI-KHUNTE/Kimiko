"""MCP endpoint — list, configure, toggle, delete, and test MCP servers."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel, Field, ValidationError

from kimiko.api.middleware.auth import require_admin, verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.services.mcp_registry import (
    MCPServerConfig,
    MCPTransport,
    get_mcp_registry,
)

router = APIRouter(
    prefix="/mcp",
    tags=["mcp"],
    dependencies=[Depends(rate_limit_middleware)],
)

ServerIdPath = Annotated[
    str,
    Path(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$"),
]


class MCPServerUpsertRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    transport: MCPTransport
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    description: str = ""
    enabled: bool = True


class MCPToggleRequest(BaseModel):
    enabled: bool | None = None


@router.get("")
async def list_mcp_servers(
    _auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """List all configured MCP servers (secrets redacted)."""
    return {"servers": get_mcp_registry().list_servers()}


@router.put("/{server_id}")
async def upsert_mcp_server(
    server_id: ServerIdPath,
    body: MCPServerUpsertRequest,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Add or update an MCP server configuration (admin only)."""
    try:
        cfg = MCPServerConfig(id=server_id, **body.model_dump())
        return get_mcp_registry().upsert_server(cfg)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.errors(),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.post("/{server_id}/toggle")
async def toggle_mcp_server(
    server_id: ServerIdPath,
    body: MCPToggleRequest | None = None,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Enable or disable an MCP server (admin only)."""
    try:
        enabled = body.enabled if body is not None else None
        return get_mcp_registry().toggle_server(server_id, enabled=enabled)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc


@router.delete("/{server_id}")
async def delete_mcp_server(
    server_id: ServerIdPath,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Delete a configured MCP server (admin only)."""
    try:
        get_mcp_registry().delete_server(server_id)
        return {"deleted": server_id}
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc


@router.post("/{server_id}/test")
async def test_mcp_server(
    server_id: ServerIdPath,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Test connectivity for HTTP/SSE MCP servers or command availability for stdio."""
    try:
        return await get_mcp_registry().test_server(server_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
