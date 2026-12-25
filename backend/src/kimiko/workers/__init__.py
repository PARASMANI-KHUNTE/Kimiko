"""Background workers — Celery tasks for async embedding and memory jobs.

Broker: Redis (Fix #8 review round 2).
"""

from __future__ import annotations

from celery import Celery
from celery.signals import worker_process_shutdown

from kimiko.config import get_settings
from kimiko.workers.async_runner import close_loop

settings = get_settings()

# ── Celery App ──
celery_app = Celery(
    "kimiko",
    broker=settings.celery_broker_url,
    backend=settings.celery_broker_url,  # Results also in Redis
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=300,  # 5 minute max per task
    worker_prefetch_multiplier=1,
)

# ── Import Workers to Register Tasks ──
import kimiko.workers.embedding_worker  # noqa: E402, F401
import kimiko.workers.fact_worker  # noqa: E402, F401
import kimiko.workers.memory_worker  # noqa: E402, F401


@worker_process_shutdown.connect
def _on_worker_process_shutdown(**_kwargs) -> None:
    """Close the worker thread's persistent event loop on process shutdown."""
    close_loop()
