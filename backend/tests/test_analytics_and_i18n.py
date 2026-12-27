"""Unit tests for #124 (opt-in anonymous analytics) and #126 (basic i18n)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kimiko.api.middleware.auth import require_admin
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.api.v1 import analytics as analytics_routes
from kimiko.config import Environment, get_settings
from kimiko.i18n import get_language, t
from kimiko.observability.analytics import AnonymousAnalytics, get_analytics


def test_analytics_disabled_by_default_and_enabled_on_consent(monkeypatch):
    monkeypatch.setenv("KIMIKO_ENV", Environment.DEVELOPMENT.value)
    monkeypatch.setenv("KIMIKO_ANALYTICS_CONSENT", "false")
    get_settings.cache_clear()
    try:
        tracker = AnonymousAnalytics()
        assert tracker.record("chat", model="qwen3.5:4b", feature="stream") is False
        assert tracker.summary()["event_count"] == 0

        monkeypatch.setenv("KIMIKO_ANALYTICS_CONSENT", "true")
        get_settings.cache_clear()
        assert tracker.record("chat", model="qwen3.5:4b", feature="stream") is True
        summary = tracker.summary()
        assert summary["enabled"] is True
        assert summary["event_count"] == 1
        assert summary["by_model"] == {"qwen3.5:4b": 1}
        assert summary["by_feature"] == {"stream": 1}
        # Never records user_id/email/prompt PII
        ev = summary["events"][0]
        assert set(ev.keys()) == {"event", "model", "feature", "vram_mode", "timestamp"}
        assert tracker.clear() == 1
        assert tracker.summary()["event_count"] == 0
    finally:
        get_settings.cache_clear()


def test_analytics_endpoints_read_and_clear(monkeypatch):
    monkeypatch.setenv("KIMIKO_ENV", Environment.DEVELOPMENT.value)
    monkeypatch.setenv("KIMIKO_ANALYTICS_CONSENT", "true")
    get_settings.cache_clear()
    app = FastAPI()
    app.include_router(analytics_routes.router)
    app.dependency_overrides[require_admin] = lambda: {"user_id": "admin", "role": "admin"}
    app.dependency_overrides[rate_limit_middleware] = lambda: None
    try:
        get_analytics().clear()
        get_analytics().record("agent_run", model="qwen3.5:4b", feature="agent")
        with TestClient(app) as client:
            res = client.get("/analytics")
            assert res.status_code == 200
            assert res.json()["event_count"] == 1

            cleared = client.delete("/analytics")
            assert cleared.status_code == 200
            assert cleared.json() == {"status": "cleared", "removed": 1}
            assert client.get("/analytics").json()["event_count"] == 0
    finally:
        app.dependency_overrides.clear()
        get_analytics().clear()
        get_settings.cache_clear()


def test_i18n_translations_and_fallback(monkeypatch):
    monkeypatch.setenv("KIMIKO_ENV", Environment.DEVELOPMENT.value)
    monkeypatch.setenv("KIMIKO_LANGUAGE", "en")
    get_settings.cache_clear()
    try:
        assert get_language() == "en"
        assert "Kimiko" in t("greeting")
        assert "error" in t("error").lower()
        assert "Kimiko" in t("system_prompt_header")
        assert "Hola" in t("greeting", language="es")

        monkeypatch.setenv("KIMIKO_LANGUAGE", "zz-unknown")
        get_settings.cache_clear()
        assert get_language() == "en"
        assert "Kimiko" in t("greeting")
    finally:
        get_settings.cache_clear()
