"""공장 SQLite 저장소 어댑터 (T-03, ERD §4·§7, NFR-15).

스키마 원본은 같은 패키지의 `schema.sql`(docs/schema.sql 과 같은 내용)이다.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

from sf.spec.ports import DocumentRecord, ItemRecord, LinkRecord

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


class SqliteSpecRepository:
    """명세 저장소의 SQLite 구현 (T-08, ERD spec_package·spec_document·spec_item·trace_link)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """BEGIN … COMMIT, 예외면 ROLLBACK (연결은 자동 커밋 모드)."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def _one(self, sql: str, *params: object) -> str | None:
        row = self._conn.execute(sql, params).fetchone()
        return None if row is None else str(row[0])

    def find_package_id(self, name: str) -> str | None:
        return self._one("SELECT id FROM spec_package WHERE name = ?", name)

    def add_package(self, package_id: str, created_at: str, name: str, root_path: str) -> None:
        self._conn.execute(
            "INSERT INTO spec_package (id, created_at, name, root_path) VALUES (?, ?, ?, ?)",
            (package_id, created_at, name, root_path),
        )

    def find_document_hash(self, package_id: str, kind: str, version: str) -> str | None:
        return self._one(
            "SELECT content_hash FROM spec_document WHERE package_id = ? AND kind = ? "
            "AND version = ?",
            package_id,
            kind,
            version,
        )

    def latest_document_id(self, package_id: str, kind: str) -> str | None:
        """같은 종류에서 뒤 버전이 없는 문서(버전 사슬의 끝)."""
        return self._one(
            "SELECT d.id FROM spec_document d WHERE d.package_id = ? AND d.kind = ? "
            "AND NOT EXISTS (SELECT 1 FROM spec_document n WHERE n.prev_document_id = d.id) "
            "ORDER BY d.created_at DESC, d.id LIMIT 1",
            package_id,
            kind,
        )

    def add_document(self, record: DocumentRecord) -> None:
        self._conn.execute(
            "INSERT INTO spec_document (id, created_at, package_id, kind, version, path, "
            "content_hash, prev_document_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.id,
                record.created_at,
                record.package_id,
                record.kind,
                record.version,
                record.path,
                record.content_hash,
                record.prev_document_id,
            ),
        )

    def upsert_item(self, record: ItemRecord) -> None:
        self._conn.execute(
            "INSERT INTO spec_item (id, created_at, package_id, document_id, item_key, kind, "
            "title, content_hash, line) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (package_id, item_key) DO UPDATE SET document_id = excluded.document_id, "
            "kind = excluded.kind, title = excluded.title, "
            "content_hash = excluded.content_hash, line = excluded.line",
            (
                record.id,
                record.created_at,
                record.package_id,
                record.document_id,
                record.item_key,
                record.kind,
                record.title,
                record.content_hash,
                record.line,
            ),
        )

    def item_ids_by_key(self, package_id: str) -> dict[str, str]:
        rows = self._conn.execute(
            "SELECT item_key, id FROM spec_item WHERE package_id = ?", (package_id,)
        )
        return {str(key): str(item_id) for key, item_id in rows}

    def replace_links(self, from_item_ids: Sequence[str], links: Sequence[LinkRecord]) -> int:
        """문서·x_req 링크 중 links 에 없는 것은 지우고 없는 것만 넣는다."""
        keep = {link.id for link in links}
        for from_id in from_item_ids:
            stale = self._conn.execute(
                "SELECT id FROM trace_link WHERE from_item_id = ? "
                "AND source IN ('document', 'x_req')",
                (from_id,),
            ).fetchall()
            for (link_id,) in stale:
                if link_id not in keep:
                    self._conn.execute("DELETE FROM trace_link WHERE id = ?", (link_id,))
        inserted = 0
        for link in links:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO trace_link (id, created_at, from_item_id, to_item_id, "
                "link_kind, source) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    link.id,
                    link.created_at,
                    link.from_item_id,
                    link.to_item_id,
                    link.link_kind,
                    link.source,
                ),
            )
            inserted += cur.rowcount
        return inserted
