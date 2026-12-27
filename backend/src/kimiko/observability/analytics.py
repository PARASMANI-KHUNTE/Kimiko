"""Opt-in anonymous usage analytics collector (#124).

Disabled by default (requires ``KIMIKO_ANALYTICS_CONSENT=true``). Stores only
non-PII operational metadata (event type, model name, feature, VRAM mode).
"""

from __future__ import annotations

import threading
from collections import deque
from datetime import UTC, datetime
from typing import Any

from kimiko.config import get_settings


class AnonymousAnalytics:
    """In-memory ring buffer for opt-in, PII-free usage telemetry."""

    def __init__(self, max_events: int = 500) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._lock = threading.Lock()

    @staticmethod
    def is_enabled() -> bool:
        return bool(get_settings().analytics_consent)

    def record(
        self,
        event: str,
        *,
        model: str | None = None,
        feature: str | None = None,
        vram_mode: str | None = None,
    ) -> bool:
        """Record an anonymous operational event when consent is enabled."""
        if not self.is_enabled():
            return False
        settings = get_settings()
        entry: dict[str, Any] = {
            "event": str(event)[:64],
            "model": str(model)[:64] if model else None,
            "feature": str(feature)[:64] if feature else None,
            "vram_mode": str(
                vram_mode or getattr(settings.vram_mode, "value", settings.vram_mode)
            )[:16],
            "timestamp": datetime.now(UTC).isoformat(),
        }
        with self._lock:
            self._events.append(entry)
        return True

    def summary(self) -> dict[str, Any]:
        with self._lock:
            events = list(self._events)
        by_model: dict[str, int] = {}
        by_feature: dict[str, int] = {}
        for ev in events:
            if ev.get("model"):
                by_model[ev["model"]] = by_model.get(ev["model"], 0) + 1
            if ev.get("feature"):
                by_feature[ev["feature"]] = by_feature.get(ev["feature"], 0) + 1
        return {
            "enabled": self.is_enabled(),
            "event_count": len(events),
            "by_model": by_model,
            "by_feature": by_feature,
            "events": events,
        }

    def clear(self) -> int:
        with self._lock:
            removed = len(self._events)
            self._events.clear()
        return removed


_analytics = AnonymousAnalytics()


def get_analytics() -> AnonymousAnalytics:
    return _analytics
