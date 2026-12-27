"""Shared typing protocols and contracts decoupling Kimiko layers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol, TypedDict, runtime_checkable

from kimiko.tools.base import BaseTool


class AuthContext(TypedDict, total=False):
    """Authenticated caller identity returned by auth middleware."""

    user_id: str
    role: str
    key_id: str


@runtime_checkable
class ToolRegistryProtocol(Protocol):
    """Interface shared by ``ToolRegistry`` and role-scoped registry views."""

    def list_tools(
        self,
        user_role: str = "user",
        capability: str | None = None,
    ) -> list[BaseTool]: ...

    def get_tool(self, name: str, user_role: str = "user") -> BaseTool | None: ...

    def get_llm_schemas(self, user_role: str = "user") -> list[dict[str, Any]]: ...


@runtime_checkable
class LLMClientProtocol(Protocol):
    """Minimal async interface expected by agents, routers, and orchestrators."""

    async def generate(
        self,
        model: str,
        prompt: str,
        *,
        system: str | None = None,
        images: list[str] | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        stop: list[str] | None = None,
    ) -> dict[str, Any]: ...

    def stream(
        self,
        model: str,
        prompt: str,
        *,
        system: str | None = None,
        images: list[str] | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]: ...

    async def list_models(self) -> list[dict[str, Any]]: ...

    async def is_model_loaded(self, model: str) -> bool: ...


@runtime_checkable
class PerfRecorderProtocol(Protocol):
    """Callback contract for recording tool/plugin execution timings."""

    def __call__(
        self,
        plugin_name: str,
        duration_ms: float,
        *,
        memory_delta_kb: float = 0.0,
        is_error: bool = False,
    ) -> None: ...
