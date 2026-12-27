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


def _make_stream_client(lines: list[str], status_code: int = 200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.iter_lines.return_value = iter(lines)
    resp.read.return_value = b"boom"
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = None

    client = MagicMock()
    client.stream.return_value = resp
    client.__enter__.return_value = client
    client.__exit__.return_value = None
    return client


def test_ask_streams_tokens_from_chat_stream(monkeypatch):
    client = _make_stream_client(
        [
            'data: {"event":"token","data":"Hello "}',
            'data: {"event":"token","data":"from Kimiko"}',
            'data: {"event":"done"}',
        ]
    )
    monkeypatch.setattr("kimiko.interface.cli.httpx.Client", lambda **_kw: client)

    result = runner.invoke(cli.app, ["ask", "hi"])
    assert result.exit_code == 0
    assert "Hello from Kimiko" in result.output
    called_args = client.stream.call_args
    assert called_args[0] == ("POST", f"{cli.API_URL}/chat/stream")
    assert called_args[1]["json"]["model"] == cli.settings.default_model


def test_ask_handles_http_timeout_without_crashing(monkeypatch):
    client = MagicMock()
    client.stream.side_effect = httpx.ReadTimeout("timed out")
    client.__enter__.return_value = client
    client.__exit__.return_value = None

    monkeypatch.setattr("kimiko.interface.cli.httpx.Client", lambda **_kw: client)

    result = runner.invoke(cli.app, ["ask", "hi"])
    assert result.exit_code == 0
    assert "Request failed" in result.output


def test_ask_warns_on_truncated_stream(monkeypatch):
    client = _make_stream_client(['data: {"event":"token","data":"partial"}'])
    monkeypatch.setattr("kimiko.interface.cli.httpx.Client", lambda **_kw: client)

    result = runner.invoke(cli.app, ["ask", "hi"])
    assert result.exit_code == 0
    assert "partial" in result.output
    assert "ended unexpectedly" in result.output


def test_chat_streams_and_reuses_single_client(monkeypatch):
    created = []

    def fake_client(**_kw):
        c = MagicMock()
        c.__enter__.return_value = c
        c.__exit__.return_value = None

        def fake_stream(*_args, **_kwargs):
            r = MagicMock()
            r.status_code = 200
            r.iter_lines.return_value = iter(
                [
                    'data: {"event":"token","data":"Chat reply!"}',
                    'data: {"event":"done"}',
                ]
            )
            r.__enter__.return_value = r
            r.__exit__.return_value = None
            return r

        c.stream.side_effect = fake_stream
        created.append(c)
        return c

    monkeypatch.setattr("kimiko.interface.cli.httpx.Client", fake_client)

    result = runner.invoke(cli.app, ["chat"], input="hello\nhow are you\nexit\n")
    assert result.exit_code == 0
    assert result.output.count("Chat reply!") == 2
    assert len(created) == 1
    assert created[0].stream.call_count == 2
