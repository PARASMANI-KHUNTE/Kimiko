"""Approval-gated PowerShell tool for Windows desktop workflows (Issue #111).

Always queues scripts via POST /powershell/run using KIMIKO_OS_AGENT_TOKEN.
Never receives confirm_token or UI_TOKEN and cannot self-approve.
"""

from __future__ import annotations

import os
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from kimiko.tools.base import BaseTool


class PowerShellArgs(BaseModel):
    script: str = Field(
        ...,
        min_length=1,
        max_length=10_000,
        description="PowerShell script to propose for user approval (max 10,000 chars).",
    )
    cwd: str | None = Field(None, description="Optional working directory inside allowed roots.")
    reason: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Model-written explanation shown as untrusted context to the reviewer.",
    )
    timeout: int = Field(
        default=120,
        ge=1,
        le=300,
        description="Execution timeout in seconds (default 120, max 300).",
    )
    mode: Literal["background", "gui"] = Field(
        default="background",
        description="'background' captures stdout/stderr; 'gui' launches detached without waiting.",
    )


class PowerShellTool(BaseTool):
    timeout: float = 310.0

    def __init__(self) -> None:
        super().__init__(
            name="powershell_run",
            description=(
                "Propose a PowerShell script for Windows automation/installs (e.g., winget, Blender). "
                "ALWAYS requires explicit human approval in the UI."
            ),
            capabilities=["os_powershell"],
        )

    @property
    def args_schema(self) -> type[BaseModel]:
        return PowerShellArgs

    async def run(
        self,
        script: str,
        reason: str,
        cwd: str | None = None,
        timeout: int = 120,
        mode: Literal["background", "gui"] = "background",
    ) -> str:
        from kimiko.config import get_settings
        from kimiko.tools.os_bridge import get_os_bridge_headers, poll_bridge_approval

        os_bridge_url = get_settings().os_bridge_url
        headers = get_os_bridge_headers()
        agent_token = os.environ.get("KIMIKO_OS_AGENT_TOKEN")
        if agent_token:
            headers = {**headers, "X-Kimiko-Bridge-Token": agent_token}

        try:
            async with httpx.AsyncClient(timeout=timeout + 20.0) as client:
                resp = await client.post(
                    f"{os_bridge_url}/powershell/run",
                    json={
                        "script": script,
                        "cwd": cwd,
                        "reason": reason,
                        "timeout": timeout,
                        "mode": mode,
                    },
                    headers=headers,
                )
                if resp.status_code != 200:
                    return f"Error: OS Bridge returned HTTP {resp.status_code}: {resp.text}"

                action_id = resp.json().get("action_id")
                outcome, payload = await poll_bridge_approval(
                    client, os_bridge_url, action_id, headers
                )
                if outcome == "completed" and payload is not None:
                    if payload.get("launched"):
                        return f"Launched GUI process (pid={payload.get('pid')})."
                    return (
                        f"EXIT CODE: {payload.get('exit_code')}\n"
                        f"TIMED OUT: {payload.get('timed_out')}\n"
                        f"STDOUT:\n{payload.get('stdout', '')}\n"
                        f"STDERR:\n{payload.get('stderr', '')}"
                    )
                if outcome == "denied":
                    return f"PowerShell action {action_id} was denied by the user."
                if outcome == "missing_result":
                    return f"Action {action_id} completed, but result could not be retrieved."
                return f"Action {action_id} timed out waiting for user approval."
        except Exception as exc:
            return f"Failed to execute PowerShell proposal: {exc}"
