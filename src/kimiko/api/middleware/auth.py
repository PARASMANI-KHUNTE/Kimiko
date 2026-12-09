"""Authentication middleware — hashed API key validation.

Keys stored in PostgreSQL, cached in Redis for performance.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import UTC, datetime

import structlog
from fastapi import HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.hash import bcrypt
from sqlalchemy import select

from kimiko.config import get_settings
from kimiko.db.redis import get_redis
from kimiko.db.session import session_scope
from kimiko.models.database import ApiKey

logger = structlog.get_logger(__name__)
security = HTTPBearer(auto_error=False)

# Redis cache TTL for validated keys (5 minutes)
KEY_CACHE_TTL = 300


def lookup_hash_for(token: str) -> str:
    """Compute a fast, non-reversible SHA-256 index digest for an API key."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _cache_key_for(token: str) -> str:
    """Cache key derived from the full token, never from a readable prefix."""
    return f"auth:key:{lookup_hash_for(token)}"


async def verify_api_key(
    credentials: HTTPAuthorizationCredentials | None = Security(security),
) -> dict:
    """FastAPI dependency: validates the bearer token against stored API keys.

    In development mode, allows requests without authentication.
    """
    settings = get_settings()

    # Dev mode: skip auth if no credentials provided
    if settings.is_development and credentials is None:
        return {"user_id": "dev-user", "role": "admin"}

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    cache_key = _cache_key_for(token)

    # Check Redis cache first
    try:
        redis = get_redis()
        cached = await redis.get(cache_key)
        if cached:
            return json.loads(cached)
    except Exception:
        pass  # Redis unavailable, fall through to master key / DB

    # Phase 1 master key. Compare in full, in constant time.
    if hmac.compare_digest(
        token.encode("utf-8"), settings.api_secret_key.encode("utf-8")
    ):
        user_info = {"user_id": "admin", "role": "admin"}
        await _cache_key(token, user_info)
        return user_info

    # Database-backed keys: O(1) lookup by SHA-256 index, with bounded fallback
    # for legacy rows created before key_lookup_hash existed.
    lookup_hash = lookup_hash_for(token)
    try:
        async with session_scope() as session:
            indexed_result = await session.execute(
                select(ApiKey)
                .where(
                    ApiKey.is_active.is_(True),
                    ApiKey.key_lookup_hash == lookup_hash,
                )
                .limit(5)
            )
            candidates = list(indexed_result.scalars().all())
            if not candidates:
                legacy_result = await session.execute(
                    select(ApiKey)
                    .where(
                        ApiKey.is_active.is_(True),
                        ApiKey.key_lookup_hash.is_(None),
                    )
                    .limit(100)
                )
                candidates = list(legacy_result.scalars().all())

            for api_key in candidates:
                try:
                    valid = await asyncio.to_thread(
                        verify_key_hash, token, api_key.key_hash
                    )
                except (ValueError, TypeError):
                    continue  # Skip malformed stored hashes
                if valid:
                    api_key.last_used_at = datetime.now(UTC)
                    if getattr(api_key, "key_lookup_hash", None) is None:
                        api_key.key_lookup_hash = lookup_hash
                    user_info = {
                        "user_id": str(api_key.user_id),
                        "role": api_key.role,
                        "key_id": str(api_key.id),
                    }
                    await _cache_key(token, user_info)
                    return user_info
    except Exception as exc:
        # Database is optional for the master-key-only development setup.
        logger.warning("api_key_database_lookup_failed", error=str(exc))

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API key",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _cache_key(token: str, user_info: dict) -> None:
    """Cache a validated key in Redis under a hash of the full token."""
    try:
        redis = get_redis()
        await redis.set(
            _cache_key_for(token),
            json.dumps(user_info),
            ex=KEY_CACHE_TTL,
        )
    except Exception:
        pass  # Non-critical


def hash_api_key(key: str) -> str:
    """Hash an API key for storage."""
    return bcrypt.hash(key)


def verify_key_hash(key: str, key_hash: str) -> bool:
    """Verify a key against its hash."""
    return bcrypt.verify(key, key_hash)


async def require_admin(
    auth: dict = Security(verify_api_key),
) -> dict:
    """FastAPI dependency: require an admin API key."""
    if auth.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return auth


def authorize_user_id(auth: dict, requested_user_id: str | None = None) -> str:
    """Resolve and authorize the effective ``user_id`` for a request.

    Admins (and dev-mode / test overrides without a restricted ``user`` role)
    may target any ``requested_user_id``. Standard ``user`` keys are restricted
    to their own ``auth["user_id"]`` and receive ``403 Forbidden`` if they
    attempt to access another tenant's data.
    """
    from kimiko.db.bootstrap import DEFAULT_USER_ID, DEFAULT_USERNAME, resolve_user_id

    role = auth.get("role")
    auth_user_id = auth.get("user_id")

    if role == "user" and auth_user_id:
        resolved_auth = resolve_user_id(str(auth_user_id))
        if requested_user_id:
            if requested_user_id == DEFAULT_USERNAME:
                requested_resolved = str(DEFAULT_USER_ID)
            else:
                requested_resolved = resolve_user_id(requested_user_id)
            if requested_resolved != resolved_auth:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cannot access another user's resources",
                )
        return resolved_auth

    return resolve_user_id(requested_user_id or auth_user_id)
