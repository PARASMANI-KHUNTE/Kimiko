"""Unit and headless Pilot tests for the Kimiko TUI chat panel."""

from __future__ import annotations

import pytest

from kimiko.interface import tui_client
from kimiko.interface.tui_client import SlashCommand, parse_slash_command


def test_parse_slash_command():
    assert parse_slash_command("hello world") is None
    assert parse_slash_command("/") is None
    assert parse_slash_command("/help") == SlashCommand(name="help", arg="")
    assert parse_slash_command("/mode swarm") == SlashCommand(name="mode", arg="swarm")
    assert parse_slash_command("/MODEL qwen3.5:9b") == SlashCommand(name="model", arg="qwen3.5:9b")
    assert parse_slash_command("/session my dev session") == SlashCommand(
        name="session", arg="my dev session"
    )


@pytest.mark.asyncio()
async def test_tui_pilot_slash_commands_and_chat_stream(monkeypatch):
    pytest.importorskip("textual")
    from kimiko.interface.tui import KimikoTUI

    async def fake_health(_url):
        return True, "ok"

    async def fake_get_json(_url, _headers, _path):
        return {"pending": None}

    async def fake_stream_chat(_url, _headers, *, message, model, session_id):
        assert message == "hi kimiko"
        assert model == "custom:3b"
        assert session_id == "s1"
        yield ("token", "Hello ")
        yield ("token", "from TUI!")
        yield ("done", "")

    monkeypatch.setattr(tui_client, "check_health", fake_health)
    monkeypatch.setattr(tui_client, "get_json", fake_get_json)
    monkeypatch.setattr(tui_client, "stream_chat", fake_stream_chat)

    app = KimikoTUI(
        api_url="http://127.0.0.1:8000/v1",
        headers={},
        model="qwen3.5:4b",
        mode="chat",
        session_id="s1",
    )
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.health_text == "ok"

        composer = app.query_one("#composer")
        composer.value = "/mode swarm"
        await pilot.press("enter")
        await pilot.pause()
        assert app.mode == "swarm"

        composer.value = "/verify on"
        await pilot.press("enter")
        await pilot.pause()
        assert app.verify_swarm is True

        composer.value = "/mode chat"
        await pilot.press("enter")
        composer.value = "/model custom:3b"
        await pilot.press("enter")
        composer.value = "hi kimiko"
        await pilot.press("enter")
        await pilot.pause(0.1)

        await pilot.press("ctrl+b")
        assert "hidden" in app.query_one("#sidebar").classes
        await pilot.press("ctrl+l")
        assert app.swarm_tasks == []
