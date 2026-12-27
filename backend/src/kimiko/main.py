"""Kimiko AI — FastAPI application entry point.

Lifespan manages startup/shutdown of all services:
Redis, PostgreSQL, Qdrant, Ollama, and observability.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from kimiko import __version__
from kimiko.api.middleware.logging import LoggingMiddleware
from kimiko.api.router import root_router, v1_router
from kimiko.config import get_settings
from kimiko.core.observability import init_metrics

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifecycle — initialize and tear down all services."""
    settings = get_settings()
    logger.info("kimiko_starting", version=__version__, env=settings.env.value)

    # ── Startup ──

    # 1-3. Redis, PostgreSQL, and Qdrant are independent; connect in parallel
    # so cold starts are not the sum of three sequential handshakes.
    from kimiko.db.qdrant import close_qdrant, init_qdrant
    from kimiko.db.redis import close_redis, init_redis
    from kimiko.db.session import close_db, init_db

    init_results = await asyncio.gather(
        init_redis(), init_db(), init_qdrant(), return_exceptions=True
    )
    init_errors = [res for res in init_results if isinstance(res, BaseException)]
    if init_errors:
        for name, closer in (
            ("qdrant", close_qdrant),
            ("redis", close_redis),
            ("db", close_db),
        ):
            try:
                await closer()
            except Exception as exc:
                logger.warning("startup_rollback_close_failed", service=name, error=str(exc))
        raise init_errors[0]
    logger.info("datastores_connected")

    # 4. LLM Service (Ollama)
    from kimiko.services.llm import init_llm_service
    init_llm_service()
    logger.info("llm_service_initialized", url=settings.ollama_base_url)

    # 5. Embedding Service
    from kimiko.services.embedding import init_embedding_service
    init_embedding_service()
    logger.info("embedding_service_initialized", model=settings.embedding_model)

    # 6. Metrics
    init_metrics()
    logger.info("metrics_initialized")

    # 7. GPU Monitor (Phase 5 — background telemetry)
    from kimiko.observability.gpu_monitor import gpu_monitor_loop
    gpu_task = asyncio.create_task(gpu_monitor_loop(interval_seconds=5))
    logger.info("gpu_monitor_started")

    logger.info("kimiko_ready", port=settings.api_port)

    yield

    # ── Shutdown ──
    logger.info("kimiko_shutting_down")

    # Cancel GPU monitor
    gpu_task.cancel()
    try:
        await gpu_task
    except asyncio.CancelledError:
        pass

    from kimiko.api.deps import _orchestrator
    from kimiko.db.qdrant import close_qdrant
    from kimiko.db.redis import close_redis
    from kimiko.db.session import close_db
    from kimiko.services.embedding import close_embedding_service
    from kimiko.services.llm import close_llm_service

    if _orchestrator is not None:
        try:
            _orchestrator.plugin_manager.shutdown_all()
        except Exception as exc:
            logger.warning("shutdown_cleanup_failed", service="plugins", error=str(exc))

    for name, closer in (
        ("llm", close_llm_service),
        ("embedding", close_embedding_service),
        ("qdrant", close_qdrant),
        ("redis", close_redis),
        ("db", close_db),
    ):
        try:
            await closer()
        except Exception as exc:
            logger.warning("shutdown_cleanup_failed", service=name, error=str(exc))

    logger.info("kimiko_stopped")


def create_app() -> FastAPI:
    """FastAPI application factory."""
    settings = get_settings()

    # Configure structlog
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.dev.ConsoleRenderer() if settings.is_development
            else structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(0),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    app = FastAPI(
        title="Kimiko AI",
        description="Intelligent AI middleware platform",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.is_development else None,
        redoc_url="/redoc" if settings.is_development else None,
    )

    # ── Middleware (order matters: last added = first executed) ──

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if settings.is_development else [],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Structured logging + metrics
    app.add_middleware(LoggingMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=settings.compression_min_bytes)

    # ── Routes ──
    app.include_router(root_router)
    app.include_router(v1_router)

    return app


# Module-level app for uvicorn
app = create_app()
