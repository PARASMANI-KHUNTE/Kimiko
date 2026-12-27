"""Shared async client helpers for OS bridge approval-gated tool calls."""

from __future__ import annotations

from typing import Any

import httpx

from kimiko.config import get_settings
from kimiko.tools.os_bridge import get_os_bridge_headers, poll_bridge_approval


async def submit_bridge_action(
    endpoint: str,
    payload: dict[str, Any],
    *,
    timeout: float = 130.0,
    headers_override: dict[str, str] | None = None,
    bridge_url: str | None = None,
    max_attempts: int = 60,
    interval: float = 2.0,
) -> tuple[str, str | None, dict[str, Any] | None]:
    """Queue an action on the OS bridge and poll its non-secret status until settled.

    Returns ``(outcome, action_id, result_payload)`` where ``outcome`` is one of:
    ``"completed"``, ``"denied"``, ``"missing_result"``, ``"timeout"``, ``"http_error"``,
    or ``"error"``.
    """
    base_url = (bridge_url or get_settings().os_bridge_url).rstrip("/")
    headers = {**get_os_bridge_headers(), **(headers_override or {})}
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            f"{base_url}/{endpoint.lstrip('/')}",
            json=payload,
            headers=headers,
        )
        if resp.status_code != 200:
            return "http_error", None, {"status_code": resp.status_code, "text": resp.text}

        action_id = resp.json().get("action_id")
        outcome, result = await poll_bridge_approval(
            client,
            base_url,
            action_id,
            headers,
            max_attempts=max_attempts,
            interval=interval,
        )
        return outcome, action_id, result
