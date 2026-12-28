"""Async HTTP/SSE client and slash-command parser for the Kimiko TUI."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class SlashCommand:
    """Parsed slash command entered in the TUI composer."""

    name: str
    arg: str = ""


def parse_slash_command(raw: str) -> SlashCommand | None:
    """Parse ``/command [args]`` input; returns ``None`` for normal prompts."""
    text = raw.strip()
    if not text.startswith("/") or len(text) < 2:
        return None
    parts = text[1:].split(None, 1)
    name = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    return SlashCommand(name=name, arg=arg)


async def _iter_sse_json(
    client: httpx.AsyncClient,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
) -> AsyncIterator[dict[str, Any]]:
    async with client.stream("POST", url, json=payload, headers=headers) as resp:
        if resp.status_code != 200:
            body = (await resp.aread()).decode("utf-8", errors="replace")
            yield {"event": "error", "data": f"HTTP {resp.status_code}: {body[:240]}"}
            return

        saw_done = False
        async for raw_line in resp.aiter_lines():
            if not raw_line or not raw_line.startswith("data:"):
                continue
            data_str = raw_line[5:].lstrip()
            if data_str == "[DONE]":
                saw_done = True
                yield {"event": "done"}
                return
            try:
                obj = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                if obj.get("event") == "done":
                    saw_done = True
                yield obj
                if saw_done:
                    return
        if not saw_done:
            yield {"event": "error", "data": "Stream ended unexpectedly before completion."}


async def check_health(base_url: str) -> tuple[bool, str]:
    """Probe the backend ``/health`` endpoint."""
    origin = base_url.rstrip("/").removesuffix("/v1")
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(f"{origin}/health")
            if resp.status_code == 200:
                status = str(resp.json().get("status", "ok"))
                return True, status
            return False, f"HTTP {resp.status_code}"
    except Exception:
        return False, "offline"


async def stream_chat(
    base_url: str,
    headers: dict[str, str],
    *,
    message: str,
    model: str,
    session_id: str,
) -> AsyncIterator[tuple[str, str]]:
    """Yield ``(kind, text)`` tuples from ``POST /v1/chat/stream``."""
    url = f"{base_url.rstrip('/')}/chat/stream"
    payload = {"message": message, "model": model, "session_id": session_id}
    async with httpx.AsyncClient(timeout=120.0) as client:
        async for obj in _iter_sse_json(client, url, payload, headers):
            ev = obj.get("event")
            if ev == "token":
                tok = obj.get("data", "")
                if isinstance(tok, str) and tok:
                    yield ("token", tok)
            elif ev == "error":
                yield ("error", str(obj.get("data", "Stream error")))
                return
            elif ev == "done":
                yield ("done", "")
                return
            else:
                delta = (
                    obj.get("choices", [{}])[0]
                    .get("delta", {})
                    .get("content", "")
                )
                if isinstance(delta, str) and delta:
                    yield ("token", delta)


async def stream_agent(
    base_url: str,
    headers: dict[str, str],
    *,
    goal: str,
    session_id: str,
    max_steps: int = 5,
) -> AsyncIterator[dict[str, Any]]:
    """Yield structured SSE events from ``POST /v1/agent/stream``."""
    url = f"{base_url.rstrip('/')}/agent/stream"
    payload = {"goal": goal, "max_steps": max_steps, "session_id": session_id}
    async with httpx.AsyncClient(timeout=180.0) as client:
        async for obj in _iter_sse_json(client, url, payload, headers):
            yield obj


async def stream_swarm(
    base_url: str,
    headers: dict[str, str],
    *,
    goal: str,
    session_id: str,
    max_steps: int = 4,
    max_subtasks: int = 5,
    verify: bool = False,
) -> AsyncIterator[dict[str, Any]]:
    """Yield structured SSE events from ``POST /v1/agent/swarm/stream``."""
    url = f"{base_url.rstrip('/')}/agent/swarm/stream"
    payload = {
        "goal": goal,
        "max_steps": max_steps,
        "max_subtasks": max_subtasks,
        "verify": verify,
        "session_id": session_id,
    }
    async with httpx.AsyncClient(timeout=240.0) as client:
        async for obj in _iter_sse_json(client, url, payload, headers):
            yield obj


async def get_json(
    base_url: str, headers: dict[str, str], path: str
) -> dict[str, Any]:
    """Perform a GET request against ``base_url + path``."""
    url = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {"data": data}


async def send_json(
    base_url: str,
    headers: dict[str, str],
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Perform a POST/PUT/DELETE JSON request against ``base_url + path``."""
    url = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.request(method, url, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {"data": data}


async def decide_approval(
    base_url: str,
    headers: dict[str, str],
    *,
    action_id: str,
    approve: bool,
) -> dict[str, Any]:
    """Confirm or deny a pending OS bridge action via the API proxy."""
    endpoint = "confirm" if approve else "deny"
    url = f"{base_url.rstrip('/')}/agent/approvals/{endpoint}"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, json={"action_id": action_id}, headers=headers)
        resp.raise_for_status()
        return resp.json()
