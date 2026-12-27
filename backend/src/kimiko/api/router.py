"""Top-level API router — mounts all v1 endpoints."""

from __future__ import annotations

from fastapi import APIRouter
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from starlette.responses import Response

from kimiko import __version__
from kimiko.api.v1 import (
    agent,
    analytics,
    audio,
    chat,
    documents,
    mcp,
    memory,
    models,
    plugins,
    providers,
)
from kimiko.memory.short_term import ShortTermMemory
from kimiko.models.schemas import HealthResponse

# ── v1 Router ──
v1_router = APIRouter(prefix="/v1")
v1_router.include_router(chat.router)
v1_router.include_router(memory.router)
v1_router.include_router(models.router)
v1_router.include_router(agent.router)
v1_router.include_router(documents.router)
v1_router.include_router(audio.router)
v1_router.include_router(plugins.router)
v1_router.include_router(providers.router)
v1_router.include_router(mcp.router)
v1_router.include_router(analytics.router)

# ── Root Router ──
root_router = APIRouter()


@root_router.get("/dashboard", tags=["dashboard"])
async def dashboard_info():
    """Information about the Next.js dashboard."""
    return {
        "message": "The Kimiko Dashboard is now a Next.js application.",
        "location": "frontend/ directory",
        "dev_url": "http://localhost:3000",
        "api_url": "http://localhost:8000/v1"
    }


@root_router.get("/health", response_model=HealthResponse, tags=["system"])
async def health_check() -> HealthResponse:
    """System health check."""
    services: dict[str, str] = {}

    # Check PostgreSQL
    try:
        from kimiko.db.session import session_scope

        async with session_scope() as session:
            await session.execute(text("SELECT 1"))
        services["postgres"] = "ok"
    except Exception:
        services["postgres"] = "error"

    # Check Redis
    try:
        from kimiko.db.redis import get_redis
        redis = get_redis()
        await redis.ping()
        services["redis"] = "ok"
    except Exception:
        services["redis"] = "error"

    # Check active LLM provider
    try:
        from kimiko.services.llm import get_llm_service
        from kimiko.services.provider_registry import get_provider_registry

        active_id = get_provider_registry().active_provider_id
        llm = get_llm_service()
        healthy = await llm.health_check()
        services[f"llm:{active_id}"] = "ok" if healthy else "error"
    except Exception:
        services["llm"] = "error"

    # Check Qdrant
    try:
        from kimiko.db.qdrant import get_qdrant
        qdrant = get_qdrant()
        await qdrant.get_collections()
        services["qdrant"] = "ok"
    except Exception:
        services["qdrant"] = "error"

    status = "ok" if all(v == "ok" for v in services.values()) else "degraded"

    return HealthResponse(
        status=status,
        version=__version__,
        services=services,
    )


@root_router.get("/metrics", tags=["system"])
async def metrics() -> Response:
    """Prometheus metrics endpoint."""
    await ShortTermMemory().refresh_active_session_count()
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )

