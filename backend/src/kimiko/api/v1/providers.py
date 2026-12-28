"""Providers endpoint — list, configure, delete, test, and switch AI providers at runtime."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel, Field, ValidationError

from kimiko.api.middleware.auth import require_admin, verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.services.provider_registry import (
    ProviderConfig,
    ProviderType,
    get_provider_registry,
)
from kimiko.services.task_router import (
    TaskRouteRule,
    TaskType,
    get_task_routing_registry,
)

router = APIRouter(
    prefix="/providers",
    tags=["providers"],
    dependencies=[Depends(rate_limit_middleware)],
)

ProviderIdPath = Annotated[
    str,
    Path(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$"),
]


class ProviderUpsertRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    type: ProviderType
    base_url: str = Field(..., min_length=1)
    default_model: str = Field(..., min_length=1)
    api_key: str | None = None
    clear_api_key: bool = False
    enabled: bool = True


class ActiveProviderRequest(BaseModel):
    provider_id: str = Field(..., min_length=1, max_length=64)
    model: str | None = None


class TaskRouteRequest(BaseModel):
    provider_id: str = Field(..., min_length=1, max_length=64)
    model: str = Field(..., min_length=1, max_length=120)
    fallback_provider_id: str | None = None
    fallback_model: str | None = None


class TaskResolveRequest(BaseModel):
    task_type: TaskType
    record: bool = False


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


@router.get("/routing")
async def get_task_routing(
    _auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return task-based provider/model routing rules and call counters."""
    return get_task_routing_registry().list_routing()


@router.put("/routing/{task_type}")
async def upsert_task_route(
    task_type: TaskType,
    body: TaskRouteRequest,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Assign a provider/model pair to a specific task type (admin only)."""
    try:
        rule = TaskRouteRule(task_type=task_type, **body.model_dump())
        return get_task_routing_registry().set_rule(rule)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.delete("/routing/{task_type}")
async def delete_task_route(
    task_type: TaskType,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Reset a task route back to the active default provider/model (admin only)."""
    existed = get_task_routing_registry().delete_rule(task_type)
    return {"task_type": task_type, "reset": existed}


@router.post("/routing/resolve")
async def resolve_task_route(
    body: TaskResolveRequest,
    _auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """Resolve which provider/model serves ``task_type``."""
    return get_task_routing_registry().resolve(body.task_type, record=body.record)


@router.put("/{provider_id}")
async def upsert_provider(
    provider_id: ProviderIdPath,
    body: ProviderUpsertRequest,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Add or update an AI provider configuration (admin only)."""
    registry = get_provider_registry()
    payload = body.model_dump(exclude={"clear_api_key"})
    try:
        cfg = ProviderConfig(id=provider_id, **payload)
        return registry.upsert_provider(cfg, clear_api_key=body.clear_api_key)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.errors(),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.delete("/{provider_id}")
async def delete_provider(
    provider_id: ProviderIdPath,
    _auth: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Delete a custom AI provider configuration (admin only)."""
    registry = get_provider_registry()
    try:
        registry.delete_provider(provider_id)
        return {"deleted": provider_id}
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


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
    provider_id: ProviderIdPath,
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
