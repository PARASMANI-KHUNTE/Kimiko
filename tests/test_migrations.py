"""Regression tests for the Alembic revision chain (issue #9)."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from alembic import command
from kimiko.config import Environment, get_settings

BASE_REVISION = "5f8a1c2d3e4b"
USER_FACT_REVISION = "904f1b76fdd3"
HEAD_REVISION = "b7c9d1e2f3a4"


def _script_directory() -> ScriptDirectory:
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(config)


def test_revision_chain_starts_with_core_tables():
    script = _script_directory()

    assert script.get_heads() == [HEAD_REVISION]
    revisions = {revision.revision: revision for revision in script.walk_revisions()}

    base = revisions[BASE_REVISION]
    assert base.down_revision is None
    assert "users" in Path(base.path).read_text(encoding="utf-8")
    assert "api_keys" in Path(base.path).read_text(encoding="utf-8")
    assert "memories" in Path(base.path).read_text(encoding="utf-8")
    assert "user_activity" in Path(base.path).read_text(encoding="utf-8")

    assert revisions[USER_FACT_REVISION].down_revision == BASE_REVISION
    assert revisions[HEAD_REVISION].down_revision == USER_FACT_REVISION


def test_offline_upgrade_builds_complete_schema(capsys):
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))

    command.upgrade(config, "head", sql=True)
    sql = capsys.readouterr().out

    for table in ("users", "api_keys", "memories", "user_activity", "user_facts"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql


def test_production_disables_startup_schema_creation(monkeypatch):
    monkeypatch.setenv("KIMIKO_ENV", Environment.PRODUCTION.value)
    monkeypatch.setenv("KIMIKO_API_SECRET_KEY", "production-test-secret")
    monkeypatch.setenv("KIMIKO_AUTO_CREATE_SCHEMA", "true")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.is_production
        assert settings.auto_create_schema is False
    finally:
        get_settings.cache_clear()
