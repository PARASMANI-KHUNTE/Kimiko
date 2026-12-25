"""Regression checks for Dockerfile and docker-compose.yml infrastructure settings."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"


def test_dockerfile_healthcheck_and_tesseract():
    dockerfile = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    assert "raise_for_status()" in dockerfile
    assert "tesseract-ocr" in dockerfile


def test_web_dockerfile_non_root_and_healthcheck():
    web_dockerfile = (FRONTEND / "Dockerfile").read_text(encoding="utf-8")
    assert "USER kimiko" in web_dockerfile
    assert "HEALTHCHECK" in web_dockerfile


def test_docker_compose_postgres_worker_and_migrations():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "pg_isready -U $${POSTGRES_USER:-kimiko}" in compose
    assert "kimiko-migrate:" in compose
    assert "alembic upgrade head" in compose
    assert "kimiko-web:" in compose
    assert compose.count("container_name: kimiko-web") == 1

    worker_section = compose.split("kimiko-worker:", 1)[1].split("kimiko-web:", 1)[0]
    assert "KIMIKO_API_SECRET_KEY:" in worker_section
    assert "qdrant:" in worker_section
    assert "kimiko-migrate:" in worker_section
    assert "kimiko-state:/var/lib/kimiko" in worker_section


def test_docker_compose_is_valid_yaml():
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    services = data["services"]
    expected = {
        "kimiko-api",
        "redis",
        "postgres",
        "qdrant",
        "ollama",
        "kimiko-migrate",
        "kimiko-worker",
        "kimiko-web",
    }
    assert expected.issubset(services.keys())
    for name, svc in services.items():
        assert "kimiko-net" in svc.get("networks", []), f"{name} missing kimiko-net"
