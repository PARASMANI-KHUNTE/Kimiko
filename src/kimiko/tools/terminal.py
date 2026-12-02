"""Terminal tool for OS Agent — communicates with host bridge."""

import httpx
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any
from kimiko.tools.base import BaseTool

class TerminalArgs(BaseModel):
    command: str = Field(..., description="The terminal command to execute on the host.")
    cwd: Optional[str] = Field(None, description="The directory to run the command in.")

class TerminalTool(BaseTool):
    def __init__(self) -> None:
        super().__init__(
            name="terminal_run",
            description="Safely execute terminal commands (git, ls, python, etc.) on the host OS. REQUIRES USER APPROVAL.",
            capabilities=["os_terminal"],
        )

    @property
    def args_schema(self) -> type[BaseModel]:
        return TerminalArgs

    async def run(self, command: str, cwd: Optional[str] = None) -> str:
        from kimiko.config import get_settings
        from kimiko.tools.os_bridge import get_os_bridge_headers, poll_bridge_approval

        os_bridge_url = get_settings().os_bridge_url
        bridge_url = f"{os_bridge_url}/terminal/run"
        headers = get_os_bridge_headers()

        try:
            async with httpx.AsyncClient(timeout=130.0) as client:
                resp = await client.post(
                    bridge_url,
                    json={"command": command, "cwd": cwd},
                    headers=headers,
                )
                if resp.status_code != 200:
                    return f"Error: Host bridge returned {resp.status_code}"

                action_id = resp.json().get("action_id")
                outcome, payload = await poll_bridge_approval(
                    client, os_bridge_url, action_id, headers
                )
                if outcome == "completed" and payload is not None:
                    return (
                        f"STDOUT:\n{payload.get('stdout')}\n"
                        f"STDERR:\n{payload.get('stderr')}\n"
                        f"Exit Code: {payload.get('exit_code')}"
                    )
                if outcome == "denied":
                    return f"Action {action_id} was denied by the user."
                if outcome == "missing_result":
                    return f"Action {action_id} completed, but result could not be retrieved."
                if outcome == "error" and payload is not None:
                    return f"Error polling host bridge: HTTP {payload.get('status_code')}"
                return f"Action {action_id} timed out waiting for user approval."
        except Exception as e:
            return f"Terminal execution failed: {str(e)}"
