"""Shared OS bridge client helpers for host-level tools and API routes."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)


def get_os_bridge_headers() -> dict[str, str]:
    """Build auth headers for the local OS bridge if a token is configured."""
    from kimiko.config import get_settings

    token = (
        get_settings().os_bridge_token
        or os.environ.get("KIMIKO_OS_BRIDGE_TOKEN", "")
        or os.environ.get("KIMIKO_OS_AGENT_TOKEN", "")
    )
    if not token:
        logger.warning("KIMIKO_OS_BRIDGE_TOKEN is not set; OS bridge requests will be rejected.")
    return {"X-Kimiko-Bridge-Token": token} if token else {}


async def poll_bridge_approval(
    client: httpx.AsyncClient,
    os_bridge_url: str,
    action_id: str,
    headers: dict[str, str],
    max_attempts: int = 60,
    interval: float = 2.0,
) -> tuple[str, dict[str, Any] | None]:
    """Poll the OS bridge until a queued action is confirmed, denied, or times out.

    Returns a tuple of ``(status, payload)`` where ``status`` is one of:
    ``"completed"``, ``"denied"``, ``"missing_result"``, ``"timeout"``, or ``"error"``.
    """
    for _ in range(max_attempts):
        await asyncio.sleep(interval)
        status_resp = await client.get(
            f"{os_bridge_url}/approval/status/{action_id}",
            headers=headers,
        )
        if status_resp.status_code == 200:
            state = status_resp.json().get("status")
            if state in ("pending", "executing"):
                continue
            result_resp = await client.get(
                f"{os_bridge_url}/approval/result/{action_id}",
                headers=headers,
            )
            if result_resp.status_code == 200:
                payload = result_resp.json()
                if payload.get("denied"):
                    return "denied", payload
                return "completed", payload
            return "missing_result", None

        # Legacy bridge fallback (when /approval/status is unavailable)
        if status_resp.status_code == 404:
            result_resp = await client.get(
                f"{os_bridge_url}/approval/result/{action_id}",
                headers=headers,
            )
            if result_resp.status_code == 200:
                payload = result_resp.json()
                if payload.get("denied"):
                    return "denied", payload
                return "completed", payload
            check_resp = await client.get(
                f"{os_bridge_url}/approval/pending",
                headers=headers,
            )
            if check_resp.status_code != 200:
                return "error", {"status_code": check_resp.status_code}
            pending = check_resp.json().get("pending")
            if not pending or pending.get("id") != action_id:
                return "missing_result", None
            continue

        return "error", {"status_code": status_resp.status_code}

    return "timeout", None
