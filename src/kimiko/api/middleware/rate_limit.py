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

# KEYS[1] = window key, ARGV = cutoff, score, unique member, TTL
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

# KEYS[1] = window key, ARGV[1] = cutoff
_COUNT_WINDOW_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
return redis.call('ZCARD', KEYS[1])
"""

# KEYS[1] = window key, ARGV = cutoff, score, unique member, TTL, limit
_RECORD_STEP_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
local count = redis.call('ZCARD', KEYS[1])
if count >= tonumber(ARGV[5]) then
    return -1
end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[3])
redis.call('EXPIRE', KEYS[1], ARGV[4])
return count + 1
"""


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
                str(3601),
                str(settings.rate_limit_agent_steps_per_hour),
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
    """FastAPI dependency: enforces per-minute request rate limit."""
    client_id = request.client.host if request.client else "unknown"
    await RateLimitManager.check_request_rate(client_id)
