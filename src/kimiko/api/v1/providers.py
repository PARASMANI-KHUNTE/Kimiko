"""Providers endpoint — list, configure, test, and switch AI providers at runtime."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from kimiko.api.middleware.auth import require_admin, verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.services.provider_registry import (
    ProviderConfig,
    ProviderType,
    get_provider_registry,
)

router = APIRouter(
    prefix="/providers",
    tags=["providers"],
    dependencies=[Depends(rate_limit_middleware)],
)


class ProviderUpsertRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    type: ProviderType
    base_url: str = Field(..., min_length=1)
    default_model: str = Field(..., min_length=1)
    api_key: str | None = None
    enabled: bool = True


class ActiveProviderRequest(BaseModel):
    provider_id: str = Field(..., min_length=1, max_length=64)
    model: str | None = None


@router.get("")
async def list_providers(
    _auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """List all configured AI providers and the currently active provider/model."""
    registry = get_provider_registry()
    return {
        "active": registry.get_active(),
        "providers": registry.list_providers(),
    }


@router.put("/{provider_id}")
async def upsert_provider(
    provider_id: str,
    body: ProviderUpsertRequest,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Add or update an AI provider configuration (admin only)."""
    registry = get_provider_registry()
    cfg = ProviderConfig(id=provider_id, **body.model_dump())
    return registry.upsert_provider(cfg)


@router.post("/active")
async def switch_active_provider(
    body: ActiveProviderRequest,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Switch the active AI provider and model at runtime (admin only)."""
    registry = get_provider_registry()
    try:
        return registry.set_active(body.provider_id, model=body.model)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.post("/{provider_id}/test")
async def test_provider(
    provider_id: str,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Test connectivity and latency for a configured AI provider."""
    registry = get_provider_registry()
    try:
        return await registry.test_provider(provider_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
