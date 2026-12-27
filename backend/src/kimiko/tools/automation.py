"""App Automation Tool — allows Kimiko to interact with applications via the OS Bridge."""

from typing import Any

import httpx
from pydantic import BaseModel, Field

from kimiko.tools.base import BaseTool


class AutomationArgs(BaseModel):
    action: str = Field(..., description="The automation action to perform: 'app_open', 'app_focus', 'app_type', 'app_click'.")
    params: dict[str, Any] = Field(default_factory=dict, description="Parameters for the action. Example for app_open: {'path': 'notepad.exe', 'args': ''}. For app_type: {'keys': 'hello world'}. For app_click: {'title': 'Window Title', 'title_re': 'Button Text'}.")

class AppAutomationTool(BaseTool):
    def __init__(self) -> None:
        super().__init__(
            name="app_automation",
            description="Perform UI automation on Windows (open apps, type text, click elements, focus windows). REQUIRES USER APPROVAL.",
            capabilities=["os_automation"],
        )

    @property
    def args_schema(self) -> type[BaseModel]:
        return AutomationArgs

    async def run(self, action: str, params: dict[str, Any]) -> str:
        from kimiko.config import get_settings
        from kimiko.tools.os_bridge import get_os_bridge_headers, poll_bridge_approval

        os_bridge_url = get_settings().os_bridge_url
        bridge_run_url = f"{os_bridge_url}/automation/run"
        headers = get_os_bridge_headers()

        try:
            async with httpx.AsyncClient(timeout=130.0) as client:
                resp = await client.post(
                    bridge_run_url,
                    json={"action": action, "params": params},
                    headers=headers,
                )
                if resp.status_code != 200:
                    return f"Error: Host bridge returned {resp.status_code}"

                action_id = resp.json().get("action_id")
                outcome, payload = await poll_bridge_approval(
                    client, os_bridge_url, action_id, headers
                )
                if outcome == "completed" and payload is not None:
                    return f"Action {action_id} completed: {payload.get('result', 'ok')}"
                if outcome == "denied":
                    return f"Action {action_id} was denied by user."
                if outcome == "missing_result":
                    return (
                        f"Status unknown: bridge returned no result for action {action_id}. "
                        "Observe the screen or UI to verify."
                    )
                if outcome == "error" and payload is not None:
                    return f"Error polling host bridge: HTTP {payload.get('status_code')}"
                return f"Action {action_id} timed out waiting for user approval."
        except Exception as e:
            return f"Automation execution failed: {str(e)}"

    async def execute(self, action: str, params: dict[str, Any]) -> str:
        """Backward-compatible alias for legacy call sites."""
        return await self.run(action=action, params=params)
