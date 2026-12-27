"""Opt-in anonymous analytics endpoints (#124)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from kimiko.api.middleware.auth import require_admin
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.observability.analytics import get_analytics

router = APIRouter(
    prefix="/analytics",
    tags=["analytics"],
    dependencies=[Depends(rate_limit_middleware)],
)


@router.get("")
async def read_analytics(_auth: dict = Depends(require_admin)) -> dict[str, Any]:
    """Return anonymous opt-in usage analytics summary."""
    return get_analytics().summary()


@router.delete("")
async def clear_analytics(_auth: dict = Depends(require_admin)) -> dict[str, Any]:
    """Delete all stored anonymous usage analytics events."""
    removed = get_analytics().clear()
    return {"status": "cleared", "removed": removed}
