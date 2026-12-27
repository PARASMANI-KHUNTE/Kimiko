"""OS File System tool for host-level access — communicates with host bridge."""

import os
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from kimiko.tools.base import BaseTool


class FileArgs(BaseModel):
    action: Literal["read", "write", "list"] = Field(
        ..., description="File operation to perform: 'read', 'write', or 'list'."
    )
    path: str = Field(..., description="The host-level path of the file/directory.")
    content: str | None = Field(None, description="The content to write to the file (for write actions).")

class OSFileSystem:
    """Utility class for host-level file operations used by the bridge."""
    @staticmethod
    def write_file(path: str, content: str) -> bool:
        try:
            parent = os.path.dirname(os.path.abspath(path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            return True
        except Exception as e:
            print(f"Error writing file: {e}")
            return False


class OSFileSystemTool(BaseTool):
    timeout: float = 135.0

    def __init__(self) -> None:
        super().__init__(
            name="os_filesystem",
            description="Perform file operations (read, write, list) on the host OS. REQUIRES USER APPROVAL FOR WRITES.",
            capabilities=["os_filesystem"],
        )

    @property
    def args_schema(self) -> type[BaseModel]:
        return FileArgs

    async def run(self, action: str, path: str, content: str | None = None) -> Any:
        from kimiko.config import get_settings
        from kimiko.tools.os_bridge import get_os_bridge_headers, poll_bridge_approval

        os_bridge_url = get_settings().os_bridge_url
        base_url = f"{os_bridge_url}/files"
        headers = get_os_bridge_headers()

        async with httpx.AsyncClient(timeout=30.0) as client:
            if action == "list":
                resp = await client.get(
                    f"{base_url}/list", params={"path": path}, headers=headers
                )
                if resp.status_code == 200:
                    data = resp.json()
                    items = data.get("items", [])
                    return "\n".join([f"[{'DIR' if i['is_dir'] else 'FILE'}] {i['name']}" for i in items])
                return f"Error listing directory: {resp.text}"

            elif action == "read":
                resp = await client.get(
                    f"{base_url}/read", params={"path": path}, headers=headers
                )
                if resp.status_code == 200:
                    return resp.json().get("content", "")
                return f"Error reading file: {resp.text}"

            elif action == "write":
                resp = await client.post(
                    f"{base_url}/write",
                    json={"path": path, "content": content},
                    headers=headers,
                )
                if resp.status_code == 200:
                    action_id = resp.json().get("action_id")
                    outcome, payload = await poll_bridge_approval(
                        client, os_bridge_url, action_id, headers
                    )
                    if outcome == "completed" and payload is not None:
                        return (
                            "File write successful."
                            if payload.get("success")
                            else "File write denied or failed."
                        )
                    if outcome == "denied":
                        return "File write denied by user."
                    if outcome == "missing_result":
                        return (
                            f"Status unknown: bridge returned no result for action {action_id}. "
                            "Check the file on disk to verify."
                        )
                    if outcome == "error" and payload is not None:
                        return f"Error polling host bridge: HTTP {payload.get('status_code')}"
                    return f"Action {action_id} timed out."
                return f"Error: {resp.text}"

        return "Action not supported."
