"""Unit tests for the Kimiko CLI."""

from __future__ import annotations

from unittest.mock import MagicMock

import httpx
import pytest

typer = pytest.importorskip("typer")
from typer.testing import CliRunner  # noqa: E402

from kimiko.interface import cli  # noqa: E402

runner = CliRunner()


def test_api_url_never_binds_to_wildcard_zero():
    assert "0.0.0.0" not in cli.API_URL


def test_ask_reads_message_content(monkeypatch):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"message": {"role": "assistant", "content": "Hello from Kimiko"}}

    client = MagicMock()
    client.post.return_value = resp
    client.__enter__.return_value = client
    client.__exit__.return_value = None

    monkeypatch.setattr("kimiko.interface.cli.httpx.Client", lambda **_kw: client)

    result = runner.invoke(cli.app, ["ask", "hi"])
    assert result.exit_code == 0
    assert "Hello from Kimiko" in result.output


def test_ask_handles_http_timeout_without_crashing(monkeypatch):
    client = MagicMock()
    client.post.side_effect = httpx.ReadTimeout("timed out")
    client.__enter__.return_value = client
    client.__exit__.return_value = None

    monkeypatch.setattr("kimiko.interface.cli.httpx.Client", lambda **_kw: client)

    result = runner.invoke(cli.app, ["ask", "hi"])
    assert result.exit_code == 0
    assert "Request failed" in result.output


def test_chat_reads_message_content(monkeypatch):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"message": {"role": "assistant", "content": "Chat reply!"}}

    client = MagicMock()
    client.post.return_value = resp
    client.__enter__.return_value = client
    client.__exit__.return_value = None

    monkeypatch.setattr("kimiko.interface.cli.httpx.Client", lambda **_kw: client)

    result = runner.invoke(cli.app, ["chat"], input="hello\nexit\n")
    assert result.exit_code == 0
    assert "Chat reply!" in result.output
