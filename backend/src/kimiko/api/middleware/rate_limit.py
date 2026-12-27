"""Rate limiter — multi-dimension Redis sliding window.

Supports:
- max_requests_per_minute (RPM)
- max_agent_steps_per_hour
- max_tokens_per_request

The Redis updates are performed by Lua scripts so trimming, counting, and
inserting happen atomically. Each request/step gets a unique sorted-set member
so simultaneous events with the same floating-point timestamp cannot overwrite
each other.
"""

from __future__ import annotations

import time
import uuid

import structlog
from fastapi import HTTPException, Request, status

from kimiko.config import get_settings
from kimiko.db.redis import get_redis

logger = structlog.get_logger(__name__)

# KEYS[1] = window key
# ARGV[1] = cutoff timestamp (entries <= cutoff are pruned)
# ARGV[2] = current score (timestamp)
# ARGV[3] = unique member ("<timestamp>:<uuid>")
# ARGV[4] = max allowed entries in window (limit)
# ARGV[5] = key expiry TTL in seconds
_SLIDING_WINDOW_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
local count = redis.call('ZCARD', KEYS[1])
if count >= tonumber(ARGV[4]) then
    return -1
end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[3])
redis.call('EXPIRE', KEYS[1], ARGV[5])
return count + 1
"""

# KEYS[1] = window key
# ARGV[1] = cutoff timestamp (entries <= cutoff are pruned)
# Note: intentionally does not call EXPIRE because this is a read-only check;
# key TTLs are maintained by the corresponding write path (record_agent_step).
_COUNT_WINDOW_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
return redis.call('ZCARD', KEYS[1])
"""

# Alias to _SLIDING_WINDOW_LUA so step recording shares the exact same ARGV order:
# (cutoff, score, unique member, limit, ttl).
_RECORD_STEP_LUA = _SLIDING_WINDOW_LUA


_MODEL_RPM_MULTIPLIERS: tuple[tuple[str, float], ...] = (
    ("3b", 1.5),
    ("4b", 1.25),
    ("7b", 0.9),
    ("8b", 0.8),
    ("9b", 0.75),
    ("vision", 0.5),
    ("llava", 0.5),
    ("70b", 0.25),
)


def get_model_rpm_limit(
    model: str,
    *,
    base_rpm: int | None = None,
    available_vram_gb: float | None = None,
) -> int:
    """Compute a per-model RPM limit scaled by model weight and available VRAM."""
    settings = get_settings()
    base = base_rpm if base_rpm is not None else settings.rate_limit_rpm
    lowered = (model or "").lower()
    multiplier = 1.0
    for marker, factor in _MODEL_RPM_MULTIPLIERS:
        if marker in lowered:
            multiplier = factor
            break
    if available_vram_gb is not None:
        if available_vram_gb < 2.0:
            multiplier *= 0.5
        elif available_vram_gb < 4.0:
            multiplier *= 0.75
    return max(1, int(round(base * multiplier)))


class RateLimitManager:
    """Multi-dimension rate limiter backed by Redis sorted sets."""

    @staticmethod
    async def check_request_rate(client_id: str) -> None:
        """Enforce per-minute request rate limit."""
        settings = get_settings()
        await RateLimitManager._sliding_window_check(
            key=f"ratelimit:rpm:{client_id}",
            limit=settings.rate_limit_rpm,
            window=60,
            label="requests per minute",
        )

    @staticmethod
    async def check_model_request_rate(
        client_id: str,
        model: str,
        *,
        available_vram_gb: float | None = None,
    ) -> int:
        """Enforce per-client, per-model RPM limit scaled by model weight and VRAM."""
        limit = get_model_rpm_limit(model, available_vram_gb=available_vram_gb)
        safe_model = (model or "default").replace(":", "_").lower()
        await RateLimitManager._sliding_window_check(
            key=f"ratelimit:model_rpm:{client_id}:{safe_model}",
            limit=limit,
            window=60,
            label=f"requests per minute for model '{model}'",
        )
        return limit

    @staticmethod
    async def check_agent_steps(client_id: str) -> None:
        """Enforce per-hour agent step limit without recording a step."""
        settings = get_settings()
        await RateLimitManager._count_window_check(
            key=f"ratelimit:agent_steps:{client_id}",
            limit=settings.rate_limit_agent_steps_per_hour,
            window=3600,
            label="agent steps per hour",
        )

    @staticmethod
    async def record_agent_step(client_id: str) -> None:
        """Record one agent step atomically."""
        try:
            settings = get_settings()
            redis = get_redis()
            now = time.time()
            key = f"ratelimit:agent_steps:{client_id}"
            await redis.eval(
                _RECORD_STEP_LUA,
                1,
                key,
                str(now - 3600),
                str(now),
                f"{now}:{uuid.uuid4()}",
                str(settings.rate_limit_agent_steps_per_hour),
                str(3601),
            )
        except Exception as e:
            logger.warning("rate_limit_record_error", error=str(e))

    @staticmethod
    def check_token_limit(token_count: int) -> None:
        """Enforce per-request token limit (synchronous, no Redis needed)."""
        settings = get_settings()
        if token_count > settings.rate_limit_max_tokens_per_request:
            logger.warning(
                "token_limit_exceeded",
                tokens=token_count,
                limit=settings.rate_limit_max_tokens_per_request,
            )
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=(
                    f"Token limit exceeded. Max "
                    f"{settings.rate_limit_max_tokens_per_request} tokens per request."
                ),
            )

    @staticmethod
    async def _sliding_window_check(
        key: str, limit: int, window: int, label: str
    ) -> None:
        """Atomically check-and-record an event in a Redis sliding window."""
        try:
            redis = get_redis()
            now = time.time()
            result = await redis.eval(
                _SLIDING_WINDOW_LUA,
                1,
                key,
                str(now - window),
                str(now),
                f"{now}:{uuid.uuid4()}",
                str(limit),
                str(window + 1),
            )
            if result == -1:
                logger.warning("rate_limit_exceeded", key=key, limit=limit)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Rate limit exceeded. Max {limit} {label}.",
                    headers={"Retry-After": str(window)},
                )
        except HTTPException:
            raise
        except Exception as e:
            # Fail-open if Redis goes down
            logger.warning("rate_limit_redis_error", error=str(e))

    @staticmethod
    async def _count_window_check(
        key: str, limit: int, window: int, label: str
    ) -> None:
        """Atomically count a window without recording a new event."""
        try:
            redis = get_redis()
            now = time.time()
            count = await redis.eval(_COUNT_WINDOW_LUA, 1, key, str(now - window))
            if count >= limit:
                logger.warning("rate_limit_exceeded", key=key, limit=limit)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Rate limit exceeded. Max {limit} {label}.",
                    headers={"Retry-After": str(window)},
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("rate_limit_redis_error", error=str(e))


async def rate_limit_middleware(request: Request) -> None:
    """FastAPI dependency: enforce per-minute RPM limit keyed by API key hash or IP."""
    import hashlib

    token = request.headers.get("X-API-Key")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()

    if token:
        client_id = f"key:{hashlib.sha256(token.encode('utf-8')).hexdigest()[:16]}"
    else:
        client_id = request.client.host if request.client else "unknown"
    await RateLimitManager.check_request_rate(client_id)
