"""Specialized agent roles and least-privilege scoped tool registries."""

from __future__ import annotations

from dataclasses import dataclass, field

from kimiko.tools.base import BaseTool
from kimiko.tools.registry import ToolRegistry


@dataclass(frozen=True)
class AgentRoleSpec:
    """Definition of a specialized swarm worker role."""

    name: str
    description: str
    system_guidance: str
    allowed_capabilities: frozenset[str] = field(default_factory=frozenset)
    max_steps: int = 4
    max_history_tokens: int = 1800
    allow_all_capabilities: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "description": self.description,
            "allowed_capabilities": (
                ["*"] if self.allow_all_capabilities else sorted(self.allowed_capabilities)
            ),
            "max_steps": self.max_steps,
            "max_history_tokens": self.max_history_tokens,
        }


DEFAULT_ROLES: dict[str, AgentRoleSpec] = {
    "researcher": AgentRoleSpec(
        name="researcher",
        description="Gathers factual context via read-only web and local file search.",
        system_guidance=(
            "You are the Research specialist. Gather verifiable facts using read-only "
            "tools and report concise, cited bullet points. Do not modify files or run commands."
        ),
        allowed_capabilities=frozenset({"web_search", "file_system", "datetime"}),
        max_steps=4,
        max_history_tokens=2000,
    ),
    "coder": AgentRoleSpec(
        name="coder",
        description="Performs technical analysis, calculations, and code inspection.",
        system_guidance=(
            "You are the Engineering specialist. Use read-only inspection, math, and "
            "safe terminal tools to verify technical details precisely."
        ),
        allowed_capabilities=frozenset({"file_system", "math", "datetime", "terminal"}),
        max_steps=5,
        max_history_tokens=2200,
    ),
    "os_operator": AgentRoleSpec(
        name="os_operator",
        description="Executes approval-gated Windows desktop, file, and PowerShell tasks.",
        system_guidance=(
            "You are the OS Operations specialist. Perform only the minimal host actions "
            "needed and clearly note when user approval is required."
        ),
        allowed_capabilities=frozenset(
            {"os_filesystem", "os_automation", "os_powershell", "system_context"}
        ),
        max_steps=4,
        max_history_tokens=1600,
    ),
    "verifier": AgentRoleSpec(
        name="verifier",
        description="Reviews gathered artifacts for accuracy, gaps, and contradictions.",
        system_guidance=(
            "You are the Verification specialist. Cross-check prerequisite findings "
            "against the goal, highlight missing evidence or contradictions, and avoid side effects."
        ),
        allowed_capabilities=frozenset({"math", "datetime", "file_system"}),
        max_steps=2,
        max_history_tokens=2000,
    ),
    "generalist": AgentRoleSpec(
        name="generalist",
        description="Fallback worker with standard read/write tool access allowed to the user.",
        system_guidance=(
            "You are a focused task specialist. Complete only your assigned subtask "
            "concisely and return structured findings."
        ),
        allow_all_capabilities=True,
        max_steps=4,
        max_history_tokens=2000,
    ),
}


def get_role_spec(role_name: str) -> AgentRoleSpec:
    """Resolve a role name case-insensitively, defaulting to ``generalist``."""
    return DEFAULT_ROLES.get((role_name or "").strip().lower(), DEFAULT_ROLES["generalist"])


class ScopedToolRegistry:
    """Least-privilege view over ``ToolRegistry`` filtered by ``AgentRoleSpec``."""

    def __init__(self, base_registry: ToolRegistry, role: AgentRoleSpec) -> None:
        self._base = base_registry
        self.role = role

    def _is_tool_allowed(self, tool: BaseTool) -> bool:
        if self.role.allow_all_capabilities:
            return True
        if not self.role.allowed_capabilities:
            return False
        tool_caps = set(getattr(tool, "capabilities", []) or [])
        return bool(tool_caps & self.role.allowed_capabilities)

    def list_tools(
        self,
        user_role: str = "user",
        capability: str | None = None,
    ) -> list[BaseTool]:
        try:
            tools = self._base.list_tools(user_role=user_role, capability=capability)
        except TypeError:
            tools = self._base.list_tools()
        return [t for t in tools if self._is_tool_allowed(t)]

    def get_tool(self, name: str, user_role: str = "user") -> BaseTool | None:
        try:
            tool = self._base.get_tool(name, user_role=user_role)
        except TypeError:
            tool = self._base.get_tool(name)
        if tool is None or not self._is_tool_allowed(tool):
            return None
        return tool

    def get_llm_schemas(self, user_role: str = "user") -> list[dict]:
        return [t.to_llm_schema() for t in self.list_tools(user_role=user_role)]
