"""공장 SQLite 저장소 어댑터 (T-03, ERD §4·§7, NFR-15).

스키마 원본은 같은 패키지의 `schema.sql`(docs/schema.sql 과 같은 내용)이다.
"""

from __future__ import annotations

import sqlite3
from importlib.resources import files
from pathlib import Path

SCHEMA_VERSION = 1


class SchemaVersionError(Exception):
    """DB의 user_version이 코드의 기대값과 다르다 (ERD §7, NFR-15)."""

    def __init__(self, current: int, expected: int = SCHEMA_VERSION) -> None:
        self.current = current
        self.expected = expected
        super().__init__(f"DB 스키마 버전 불일치: 현재 {current}, 기대 {expected}")


def _schema_sql() -> str:
    return files("sf.adapters").joinpath("schema.sql").read_text(encoding="utf-8")


def open_store(path: Path) -> sqlite3.Connection:
    """저장소를 연다. 새 파일이면 스키마를 적용하고, 아니면 버전을 확인한다."""
    is_new = not path.exists() or path.stat().st_size == 0
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    if is_new:
        conn.executescript(_schema_sql())
        return conn
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if current != SCHEMA_VERSION:
        conn.close()
        raise SchemaVersionError(current)
    return conn
