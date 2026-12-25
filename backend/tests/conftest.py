"""Test fixtures and shared configuration."""

from __future__ import annotations

import os
from urllib.parse import urlparse

import httpx
import pytest

_API_REACHABLE: bool | None = None


def _is_live_api_reachable() -> bool:
    """Probe the configured Kimiko API once per test session."""
    global _API_REACHABLE
    if _API_REACHABLE is not None:
        return _API_REACHABLE

    api_url = os.getenv("API_URL", "http://localhost:8000/v1")
    parsed = urlparse(api_url)
    health_url = f"{parsed.scheme}://{parsed.netloc}/health"
    try:
        with httpx.Client(timeout=1.0) as client:
            resp = client.get(health_url)
            _API_REACHABLE = resp.status_code < 500
    except httpx.HTTPError:
        _API_REACHABLE = False
    return _API_REACHABLE


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Skip integration tests automatically when no live API server is running."""
    if item.get_closest_marker("integration") and not _is_live_api_reachable():
        api_url = os.getenv("API_URL", "http://localhost:8000/v1")
        pytest.skip(f"Kimiko live API server is not reachable at {api_url}")


@pytest.fixture
def sample_chat_request():
    """Sample chat request for testing."""
    return {
        "messages": [{"role": "user", "content": "Hello, Kimiko!"}],
        "model": None,
        "stream": False,
        "session_id": "test-session-001",
        "user_id": "test-user-001",
        "temperature": 0.7,
    }


@pytest.fixture
def sample_memory_request():
    """Sample memory creation request."""
    return {
        "user_id": "test-user-001",
        "text": "Paras loves building robots",
        "tags": ["interest", "robotics"],
        "memory_type": "interest",
        "importance": 0.8,
    }
