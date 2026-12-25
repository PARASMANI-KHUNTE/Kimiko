"""Regression tests for the Alembic revision chain (issue #9, issue #32)."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from alembic import command
from kimiko.config import Environment, get_settings
from kimiko.models.database import Base

BASE_REVISION = "5f8a1c2d3e4b"
USER_FACT_REVISION = "904f1b76fdd3"
INDEX_REVISION = "b7c9d1e2f3a4"
SEED_REVISION = "c8d4e5f6a7b8"
HEAD_REVISION = "d1e2f3a4b5c6"


def _alembic_config() -> Config:
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    return config


def _script_directory() -> ScriptDirectory:
    return ScriptDirectory.from_config(_alembic_config())


def test_revision_chain_starts_with_core_tables():
    script = _script_directory()

    assert script.get_heads() == [HEAD_REVISION]
    ordered = list(script.walk_revisions())
    assert [rev.revision for rev in ordered] == [
        HEAD_REVISION,
        SEED_REVISION,
        INDEX_REVISION,
        USER_FACT_REVISION,
        BASE_REVISION,
    ]
    revisions = {revision.revision: revision for revision in ordered}

    base = revisions[BASE_REVISION]
    assert base.down_revision is None
    base_source = Path(base.path).read_text(encoding="utf-8")
    for table in ("users", "api_keys", "memories", "user_activity"):
        assert table in base_source

    assert revisions[USER_FACT_REVISION].down_revision == BASE_REVISION
    assert revisions[INDEX_REVISION].down_revision == USER_FACT_REVISION
    assert revisions[SEED_REVISION].down_revision == INDEX_REVISION
    assert revisions[HEAD_REVISION].down_revision == SEED_REVISION


def test_offline_upgrade_builds_complete_schema(capsys, monkeypatch):
    monkeypatch.setenv(
        "KIMIKO_DATABASE_URL",
        "postgresql+asyncpg://kimiko:kimiko@localhost:5432/kimiko",
    )
    config = _alembic_config()

    command.upgrade(config, "head", sql=True)
    sql = capsys.readouterr().out

    expected_tables = set(Base.metadata.tables.keys())
    assert expected_tables == {"users", "api_keys", "memories", "user_activity", "user_facts"}
    for table in sorted(expected_tables):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql

    expected_indexes = {
        index.name
        for table in Base.metadata.tables.values()
        for index in table.indexes
        if index.name
    }
    for index_name in sorted(expected_indexes):
        assert f"CREATE INDEX IF NOT EXISTS {index_name}" in sql or (
            f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name}" in sql
        )

    assert "11111111-1111-1111-1111-111111111111" in sql
    assert "DESC" in sql
    assert "md5" in sql


def test_alembic_env_escapes_percent_in_database_url(capsys, monkeypatch):
    monkeypatch.setenv(
        "KIMIKO_DATABASE_URL",
        "postgresql+asyncpg://kimiko:p%40ss%25word@localhost:5432/kimiko",
    )
    config = _alembic_config()
    command.upgrade(config, "head", sql=True)
    sql = capsys.readouterr().out
    assert "CREATE TABLE IF NOT EXISTS users" in sql


def test_offline_downgrade_reverses_complete_schema(capsys, monkeypatch):
    monkeypatch.setenv(
        "KIMIKO_DATABASE_URL",
        "postgresql+asyncpg://kimiko:kimiko@localhost:5432/kimiko",
    )
    config = _alembic_config()

    command.downgrade(config, f"{HEAD_REVISION}:base", sql=True)
    sql = capsys.readouterr().out

    for table in Base.metadata.tables:
        assert f"DROP TABLE IF EXISTS {table}" in sql
    for table in Base.metadata.tables.values():
        for index in table.indexes:
            if index.name:
                assert f"DROP INDEX IF EXISTS {index.name}" in sql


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
