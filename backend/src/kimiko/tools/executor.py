"""Tool execution engine — handles sandboxing, validation, audit trail, and async execution."""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from pydantic import ValidationError

from kimiko.tools.base import BaseTool

logger = structlog.get_logger(__name__)

_SENSITIVE_KEY_PARTS = ("password", "secret", "token", "api_key", "key", "auth", "credential")


class ToolExecutionError(Exception):
    """Raised when tool execution fails."""


def redact_tool_args(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Redact sensitive keys and truncate oversized values for audit logging."""
    redacted: dict[str, Any] = {}
    for key, value in kwargs.items():
        lowered = key.lower()
        if any(part in lowered for part in _SENSITIVE_KEY_PARTS):
            redacted[key] = "***REDACTED***"
        elif isinstance(value, str) and len(value) > 200:
            redacted[key] = value[:200] + "..."
        else:
            redacted[key] = value
    return redacted


class ToolExecutor:
    """Securely executes tools with sandboxing, validation, and audit logging."""

    def __init__(
        self,
        allowed_paths: list[str] | None = None,
        max_output_tokens: int = 4000,
        timeout: float = 30.0,
        audit_recorder: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        perf_recorder: Callable[..., None] | None = None,
    ) -> None:
        self.allowed_paths = [
            os.path.realpath(path) for path in (allowed_paths or [])
            if os.path.exists(path)
        ]
        self.max_output_tokens = max_output_tokens
        self.timeout = timeout
        self.audit_recorder = audit_recorder
        self.perf_recorder = perf_recorder
        self.audit_log: deque[dict[str, Any]] = deque(maxlen=100)

    async def _record_audit(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        duration_ms: float,
        status: str,
        error_preview: str | None = None,
    ) -> None:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "tool": tool_name,
            "arguments": arguments,
            "duration_ms": round(duration_ms, 2),
            "status": status,
            "error_preview": error_preview,
        }
        self.audit_log.append(entry)
        if self.perf_recorder is not None:
            try:
                self.perf_recorder(
                    tool_name,
                    duration_ms,
                    is_error=(status != "success"),
                )
            except Exception as exc:
                logger.warning("tool_perf_record_failed", tool=tool_name, error=str(exc))
        if self.audit_recorder is not None:
            try:
                await self.audit_recorder(entry)
            except Exception as exc:
                logger.warning("tool_audit_record_failed", tool=tool_name, error=str(exc))

    async def execute(self, tool: BaseTool, **kwargs: Any) -> str:
        """Execute a tool with safety checks and record an audit entry."""
        tool_name = tool.name
        redacted_args = redact_tool_args(kwargs)
        start_time = time.time()

        if tool.args_schema:
            try:
                tool.args_schema(**kwargs)
            except ValidationError as e:
                duration_ms = (time.time() - start_time) * 1000
                logger.warning("tool_validation_failed", tool=tool_name, error=str(e))
                await self._record_audit(
                    tool_name,
                    redacted_args,
                    duration_ms,
                    "validation_error",
                    error_preview=str(e)[:200],
                )
                return f"Error: Invalid arguments for {tool_name}. {str(e)}"

        try:
            logger.info("tool_execution_start", tool=tool_name, inputs=redacted_args)

            effective_timeout = getattr(tool, "timeout", None) or self.timeout
            async with asyncio.timeout(effective_timeout):
                observation = await tool.run(**kwargs)

            duration = time.time() - start_time

            if len(observation) > self.max_output_tokens * 4:
                observation = observation[:self.max_output_tokens * 4] + "... [Output Truncated]"

            logger.info(
                "tool_execution_complete",
                tool=tool_name,
                duration=f"{duration:.2f}s",
                output_preview=observation[:100],
            )
            await self._record_audit(
                tool_name,
                redacted_args,
                duration * 1000,
                "success",
            )
            return observation

        except TimeoutError:
            duration_ms = (time.time() - start_time) * 1000
            logger.error("tool_timeout", tool=tool_name, timeout=effective_timeout)
            await self._record_audit(
                tool_name,
                redacted_args,
                duration_ms,
                "timeout",
                error_preview=f"Timed out after {effective_timeout}s",
            )
            return f"Error: Tool {tool_name} timed out after {effective_timeout}s."

        except Exception as e:
            duration_ms = (time.time() - start_time) * 1000
            logger.error("tool_execution_failed", tool=tool_name, error=str(e))
            await self._record_audit(
                tool_name,
                redacted_args,
                duration_ms,
                "error",
                error_preview=str(e)[:200],
            )
            return f"Error executing {tool_name}: {str(e)}"

    def is_path_safe(self, path: str) -> bool:
        """Security helper: verify if a file path is within allowed sandboxed dirs."""
        if not self.allowed_paths:
            return False

        real_path = os.path.normcase(os.path.realpath(path))
        for allowed in self.allowed_paths:
            norm_allowed = os.path.normcase(allowed)
            try:
                if os.path.commonpath([real_path, norm_allowed]) == norm_allowed:
                    return True
            except ValueError:
                continue
        return False
