"""Regression checks for Dockerfile and docker-compose.yml infrastructure settings."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dockerfile_healthcheck_raises_for_status():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "raise_for_status()" in dockerfile


def test_docker_compose_postgres_worker_and_migrations():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "pg_isready -U $${POSTGRES_USER:-kimiko}" in compose
    assert "kimiko-migrate:" in compose
    assert "alembic upgrade head" in compose
    assert "kimiko-web:" in compose

    worker_section = compose.split("kimiko-worker:", 1)[1].split("kimiko-web:", 1)[0]
    assert "KIMIKO_API_SECRET_KEY=${KIMIKO_API_SECRET_KEY}" in worker_section
    assert "qdrant:" in worker_section
    assert "kimiko-migrate:" in worker_section
