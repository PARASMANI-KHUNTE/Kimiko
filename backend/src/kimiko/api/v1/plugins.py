"""Plugins endpoint — list, toggle, and hot-reload dynamically loaded plugins."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from kimiko.api.deps import get_orchestrator
from kimiko.api.middleware.auth import require_admin, verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.core.orchestrator import RequestOrchestrator

router = APIRouter(
    prefix="/plugins",
    tags=["plugins"],
    dependencies=[Depends(rate_limit_middleware)],
)


class PluginToggleRequest(BaseModel):
    """Optional explicit target state for toggling a plugin."""

    enabled: bool | None = None


@router.get("")
async def list_plugins(
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    _auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return metadata for every loaded plugin."""
    return {"plugins": orchestrator.plugin_manager.list_plugins()}


@router.post("/reload")
async def reload_plugins(
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Hot-reload all plugins from disk while preserving enabled/disabled state."""
    plugins = await asyncio.to_thread(orchestrator.plugin_manager.reload_plugins)
    return {"status": "reloaded", "plugins": plugins, "count": len(plugins)}


@router.post("/{name}/toggle")
async def toggle_plugin(
    name: str,
    body: PluginToggleRequest | None = None,
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Enable or disable a plugin at runtime."""
    enabled = body.enabled if body is not None else None
    updated = await asyncio.to_thread(
        orchestrator.plugin_manager.toggle_plugin, name, enabled=enabled
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Plugin '{name}' not found",
        )
    return updated


@router.get("/{name}")
async def get_plugin(
    name: str,
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    _auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return metadata for a single loaded plugin."""
    for plugin in orchestrator.plugin_manager.list_plugins():
        if plugin.get("name") == name:
            return plugin
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Plugin '{name}' not found",
    )
