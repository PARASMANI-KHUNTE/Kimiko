"""SQLite-backed plugin performance benchmark tracker (#119)."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

_DEFAULT_DB_PATH = Path.home() / ".kimiko" / "plugin_perf.db"


class PluginPerfTracker:
    """Records per-plugin/tool execution time, memory delta, and error rate."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else _DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path), timeout=5.0)

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS plugin_perf (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plugin_name TEXT NOT NULL,
                    duration_ms REAL NOT NULL,
                    memory_delta_kb REAL NOT NULL DEFAULT 0.0,
                    is_error INTEGER NOT NULL DEFAULT 0,
                    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.commit()

    def record(
        self,
        plugin_name: str,
        duration_ms: float,
        *,
        memory_delta_kb: float = 0.0,
        is_error: bool = False,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO plugin_perf (plugin_name, duration_ms, memory_delta_kb, is_error)
                VALUES (?, ?, ?, ?)
                """,
                (plugin_name, float(duration_ms), float(memory_delta_kb), 1 if is_error else 0),
            )
            conn.commit()

    def get_profiles(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    plugin_name,
                    COUNT(*) AS calls,
                    AVG(duration_ms) AS avg_duration_ms,
                    MAX(duration_ms) AS max_duration_ms,
                    AVG(memory_delta_kb) AS avg_memory_delta_kb,
                    AVG(CAST(is_error AS REAL)) AS error_rate
                FROM plugin_perf
                GROUP BY plugin_name
                ORDER BY avg_duration_ms DESC
                """
            ).fetchall()
        return [
            {
                "plugin": row[0],
                "calls": int(row[1]),
                "avg_duration_ms": round(float(row[2] or 0.0), 2),
                "max_duration_ms": round(float(row[3] or 0.0), 2),
                "avg_memory_delta_kb": round(float(row[4] or 0.0), 2),
                "error_rate": round(float(row[5] or 0.0), 4),
            }
            for row in rows
        ]

    def get_slowest(self, limit: int = 5) -> list[dict[str, Any]]:
        return self.get_profiles()[:limit]

    def get_highest_memory(self, limit: int = 5) -> list[dict[str, Any]]:
        profiles = self.get_profiles()
        profiles.sort(key=lambda item: item["avg_memory_delta_kb"], reverse=True)
        return profiles[:limit]
