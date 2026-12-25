"""Regression tests for ToolExecutor sandboxing (issue #13)."""

from __future__ import annotations

from pathlib import Path

from kimiko.tools import executor
from kimiko.tools.executor import ToolExecutor


def test_initializer_resolves_existing_allowed_paths(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    missing = tmp_path / "does-not-exist"

    tool_executor = ToolExecutor(allowed_paths=[str(allowed), str(missing)])

    assert tool_executor.allowed_paths == [str(allowed.resolve())]


def test_sibling_directory_cannot_pass_prefix_check(tmp_path):
    allowed = tmp_path / "data"
    allowed.mkdir()
    sibling = tmp_path / "data_secret"
    sibling.mkdir()
    secret = sibling / "secret.txt"
    secret.write_text("secret", encoding="utf-8")
    inside = allowed / "note.txt"
    inside.write_text("safe", encoding="utf-8")

    tool_executor = ToolExecutor(allowed_paths=[str(allowed)])

    assert tool_executor.is_path_safe(str(inside)) is True
    assert tool_executor.is_path_safe(str(allowed)) is True
    assert tool_executor.is_path_safe(str(secret)) is False
    assert tool_executor.is_path_safe(str(sibling)) is False
    assert tool_executor.is_path_safe(str(tmp_path)) is False


def test_symlink_inside_sandbox_cannot_escape(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = allowed / "link.txt"

    try:
        link.symlink_to(outside, target_is_directory=False)
    except (OSError, NotImplementedError):
        return  # Symlink creation needs elevation on some Windows setups.

    tool_executor = ToolExecutor(allowed_paths=[str(allowed)])
    assert tool_executor.is_path_safe(str(link)) is False


def test_cross_drive_commonpath_error_is_treated_as_unsafe(monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    tool_executor = ToolExecutor(allowed_paths=[str(allowed)])

    def raise_value_error(_):
        raise ValueError("Paths don't have the same drive")

    monkeypatch.setattr(executor.os.path, "commonpath", raise_value_error)
    assert tool_executor.is_path_safe(str(allowed / "file.txt")) is False


def test_empty_allowlist_denies_everything(tmp_path):
    path: Path = tmp_path / "file.txt"
    path.write_text("data", encoding="utf-8")
    assert ToolExecutor().is_path_safe(str(path)) is False
