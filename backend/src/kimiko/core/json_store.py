"""Shared atomic JSON config persistence helpers (0o600 on POSIX)."""

from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


def load_json_file(path: Path) -> dict[str, Any] | None:
    """Load a JSON object from ``path``, returning ``None`` if absent or unreadable."""
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except Exception as exc:
        logger.warning("json_store_load_failed", path=str(path), error=str(exc))
        return None


def save_json_atomic(path: Path, data: dict[str, Any], *, prefix: str = ".kimiko-") -> bool:
    """Atomically write ``data`` as JSON with restrictive file permissions on POSIX."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, indent=2)
        fd, tmp_name = tempfile.mkstemp(
            prefix=prefix, suffix=".tmp", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            if os.name != "nt":
                os.chmod(tmp_name, stat.S_IRUSR | stat.S_IWUSR)
            os.replace(tmp_name, path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return True
    except Exception as exc:
        logger.warning("json_store_save_failed", path=str(path), error=str(exc))
        return False
