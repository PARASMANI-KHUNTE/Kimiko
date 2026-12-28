"""Task-based AI provider/model routing registry with live usage counters.

Allows binding different task classes (``chat``, ``code``, ``research``,
``vision``, ``reasoning``, ``swarm``, ``os``) to specific configured
``(provider_id, model)`` pairs with automatic fallback and per-task counters.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import structlog
from pydantic import BaseModel, Field

from kimiko.core.json_store import load_json_file, save_json_atomic
from kimiko.services.provider_registry import get_provider_registry

logger = structlog.get_logger(__name__)

TaskType = Literal["chat", "code", "research", "vision", "reasoning", "swarm", "os"]

TASK_TYPES: tuple[TaskType, ...] = (
    "chat",
    "code",
    "research",
    "vision",
    "reasoning",
    "swarm",
    "os",
)

TASK_DESCRIPTIONS: dict[TaskType, str] = {
    "chat": "General conversation & quick answers",
    "code": "Coding, debugging, and technical refactors",
    "research": "Web search, synthesis, and document Q&A",
    "vision": "Screenshot and image analysis",
    "reasoning": "Deep multi-step reasoning & planning",
    "swarm": "Multi-agent DAG planning & synthesis",
    "os": "Desktop automation & host operations",
}


class TaskRouteRule(BaseModel):
    """Explicit provider/model target for a task class."""

    task_type: TaskType
    provider_id: str = Field(..., min_length=1, max_length=64)
    model: str = Field(..., min_length=1, max_length=120)
    fallback_provider_id: str | None = None
    fallback_model: str | None = None


class TaskRoutingRegistry:
    """Thread-safe persistent registry of task -> provider/model routes & counters."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or (Path.home() / ".kimiko" / "task_routing.json")
        self._lock = threading.Lock()
        self._rules: dict[str, TaskRouteRule] = {}
        self._counters: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        raw = load_json_file(self.config_path)
        if not raw:
            return
        for task_key, item in (raw.get("rules") or {}).items():
            if task_key in TASK_TYPES and isinstance(item, dict):
                try:
                    self._rules[task_key] = TaskRouteRule(**item)
                except Exception as exc:
                    logger.warning("task_route_load_failed", task=task_key, error=str(exc))
        raw_counters = raw.get("counters") or {}
        if isinstance(raw_counters, dict):
            self._counters = {
                str(k): dict(v) for k, v in raw_counters.items() if isinstance(v, dict)
            }

    def _save(self) -> None:
        save_json_atomic(
            self.config_path,
            {
                "rules": {k: v.model_dump() for k, v in self._rules.items()},
                "counters": self._counters,
            },
            prefix=".routing-",
        )

    def list_routing(self) -> dict[str, Any]:
        """Return every task type with its active rule (or default) and counter."""
        active = get_provider_registry().get_active()
        items: list[dict[str, Any]] = []
        with self._lock:
            for task_type in TASK_TYPES:
                rule = self._rules.get(task_type)
                counter = self._counters.get(task_type, {})
                items.append(
                    {
                        "task_type": task_type,
                        "description": TASK_DESCRIPTIONS[task_type],
                        "provider_id": rule.provider_id if rule else active["provider_id"],
                        "model": rule.model if rule else active["model"],
                        "fallback_provider_id": rule.fallback_provider_id if rule else None,
                        "fallback_model": rule.fallback_model if rule else None,
                        "is_custom": rule is not None,
                        "calls": int(counter.get("calls", 0)),
                        "last_used_at": counter.get("last_used_at"),
                    }
                )
        return {"active_default": active, "routes": items}

    def set_rule(self, rule: TaskRouteRule) -> dict[str, Any]:
        """Persist a routing rule after validating the target provider exists."""
        registry = get_provider_registry()
        cfg = registry.get_provider(rule.provider_id)
        if cfg is None:
            raise KeyError(f"Unknown provider '{rule.provider_id}'")
        if not cfg.enabled:
            raise ValueError(f"Provider '{rule.provider_id}' is disabled")
        if rule.fallback_provider_id:
            fb = registry.get_provider(rule.fallback_provider_id)
            if fb is None:
                raise KeyError(f"Unknown fallback provider '{rule.fallback_provider_id}'")
        with self._lock:
            self._rules[rule.task_type] = rule
            self._save()
        return rule.model_dump()

    def delete_rule(self, task_type: TaskType) -> bool:
        """Reset ``task_type`` back to the active default provider/model."""
        with self._lock:
            existed = self._rules.pop(task_type, None) is not None
            if existed:
                self._save()
        return existed

    def resolve(self, task_type: TaskType, *, record: bool = True) -> dict[str, Any]:
        """Resolve ``task_type`` to the best enabled ``(provider_id, model)`` pair."""
        registry = get_provider_registry()
        with self._lock:
            rule = self._rules.get(task_type)

        chosen_provider: str
        chosen_model: str
        reason: str

        if rule is not None:
            primary = registry.get_provider(rule.provider_id)
            if primary is not None and primary.enabled:
                chosen_provider, chosen_model, reason = rule.provider_id, rule.model, "task_rule"
            elif rule.fallback_provider_id:
                fb = registry.get_provider(rule.fallback_provider_id)
                if fb is not None and fb.enabled:
                    chosen_provider = rule.fallback_provider_id
                    chosen_model = rule.fallback_model or fb.default_model
                    reason = "task_fallback"
                else:
                    active = registry.get_active()
                    chosen_provider, chosen_model, reason = (
                        active["provider_id"],
                        active["model"],
                        "active_default",
                    )
            else:
                active = registry.get_active()
                chosen_provider, chosen_model, reason = (
                    active["provider_id"],
                    active["model"],
                    "active_default",
                )
        else:
            active = registry.get_active()
            chosen_provider, chosen_model, reason = (
                active["provider_id"],
                active["model"],
                "active_default",
            )

        if record:
            with self._lock:
                cur = self._counters.get(task_type, {})
                self._counters[task_type] = {
                    "calls": int(cur.get("calls", 0)) + 1,
                    "last_used_at": datetime.now(UTC).isoformat(),
                    "last_provider_id": chosen_provider,
                    "last_model": chosen_model,
                }
                self._save()

        return {
            "task_type": task_type,
            "provider_id": chosen_provider,
            "model": chosen_model,
            "reason": reason,
        }


_routing_registry: TaskRoutingRegistry | None = None
_routing_lock = threading.Lock()


def get_task_routing_registry() -> TaskRoutingRegistry:
    global _routing_registry
    if _routing_registry is None:
        with _routing_lock:
            if _routing_registry is None:
                _routing_registry = TaskRoutingRegistry()
    return _routing_registry
