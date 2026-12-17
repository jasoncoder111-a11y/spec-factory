"""T-08 명세 반입(ingest_package) 테스트: 실제 SQLite 어댑터 사용.

관련: T-08, F-04, BR-22, ERD spec_package·spec_document·spec_item·trace_link.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from sf.adapters.store import SqliteSpecRepository, open_store
from sf.spec.domain import SpecVersionConflict
from sf.spec.services import IngestResult, ingest_package

ALL_KINDS = {"BR", "FR", "US", "SC", "WF", "ENT", "API", "T"}
TABLES = ("spec_package", "spec_document", "spec_item", "trace_link")


def _head(version: str) -> str:
    return f"| 항목 | 값 |\n|---|---|\n| 버전 | {version} |\n\n"


def _files(prd_version: str = "v0.4", fr1_title: str = "만들기") -> dict[str, str]:
    return {
        "1-domain-definition.md": _head("v0.1") + "**BR-01** 규칙 하나\n**BR-02** 규칙 둘\n",
        "2-PRD.md": _head(prd_version)
        + f"**US-01** 사용자 이야기\n\n**FR-01** {fr1_title}\n관련: BR-01, US-01\n\n"
        + "**FR-02** 점검\n관련: BR-02, BR-99\n",
        "3-user-scenario.md": _head("v0.1") + "**SC-01** 첫 흐름\n관련: FR-01\n",
        "4-wireframes.md": _head("v0.1") + "**WF-01** 첫 화면\n관련: SC-01\n",
        "5-architecture.md": _head("v0.1") + "정의 없는 문서\n",
        "6-erd.md": _head("v0.1") + "**ENT-01** 학생\n관련: BR-01\n",
        "7-swagger.json": json.dumps(
            {
                "openapi": "3.0.3",
                "info": {"title": "가짜", "version": "1.0.0"},
                "paths": {
                    "/s": {"get": {"operationId": "API-01", "summary": "목록", "x-req": ["FR-01"]}}
                },
            },
            ensure_ascii=False,
        ),
        "8-plan.md": _head("v0.1")
        + "- [ ] T-01 저장소\n  관련: FR-01, BR-99\n- [x] T-02 파서\n  관련: T-01\n",
    }


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "factory.db")
    yield c
    c.close()


def _ingest(conn: sqlite3.Connection, files: dict[str, str]) -> IngestResult:
    return ingest_package(SqliteSpecRepository(conn), "demo", "/tmp/demo", files)


def _dump(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    return {t: sorted(conn.execute(f"SELECT * FROM {t}").fetchall()) for t in TABLES}  # noqa: S608


def _links(conn: sqlite3.Connection) -> set[tuple[str, str, str, str]]:
    rows = conn.execute(
        "SELECT f.item_key, t.item_key, l.link_kind, l.source FROM trace_link l "
        "JOIN spec_item f ON f.id = l.from_item_id JOIN spec_item t ON t.id = l.to_item_id"
    ).fetchall()
    return {(r[0], r[1], r[2], r[3]) for r in rows}


def test_ingest_package_stores_all_eight_item_kinds(conn: sqlite3.Connection) -> None:
    """T-08, F-04: 문서 8종에서 8종 ID가 spec_item 에 들어가고 문서 8행이 생긴다."""
    result = _ingest(conn, {**_files(), "README.md": "무시할 파일 **FR-77** 가짜"})
    assert (result.documents, result.items, result.links, result.skipped) == (8, 11, 9, 0)
    kinds = {r[0] for r in conn.execute("SELECT kind FROM spec_item")}
    assert kinds == ALL_KINDS
    assert conn.execute("SELECT COUNT(*) FROM spec_document").fetchone()[0] == 8
    assert conn.execute("SELECT COUNT(*) FROM spec_package").fetchone()[0] == 1
    assert conn.execute("SELECT 1 FROM spec_item WHERE item_key='FR-77'").fetchone() is None
    row = conn.execute("SELECT title, line FROM spec_item WHERE item_key='FR-01'").fetchone()
    assert tuple(row) == ("만들기", 7)


def test_ingest_package_trace_links_kind_source_and_dangling(conn: sqlite3.Connection) -> None:
    """T-08, BR-22: 링크 종류·source 가 맞고 정의 없는 참조(BR-99)는 링크가 없다."""
    _ingest(conn, _files())
    links = _links(conn)
    assert len(links) == 9
    assert ("FR-01", "BR-01", "derives", "document") in links
    assert ("FR-01", "US-01", "derives", "document") in links
    assert ("API-01", "FR-01", "realizes", "x_req") in links
    assert ("T-02", "T-01", "derives", "document") in links
    assert {k for _, _, k, _ in links} == {"derives", "realizes"}
    assert not any("BR-99" in (a, b) for a, b, _, _ in links)
    assert (
        conn.execute("SELECT COUNT(*) FROM trace_link WHERE to_ref IS NOT NULL").fetchone()[0] == 0
    )


def test_ingest_package_twice_skips_and_leaves_rows_identical(conn: sqlite3.Connection) -> None:
    """T-08, BR-22: 같은 명세를 두 번 읽으면 두 번째는 전부 건너뛰고 테이블이 같다."""
    _ingest(conn, _files())
    before = _dump(conn)
    second = _ingest(conn, _files())
    assert second.skipped == 8
    assert _dump(conn) == before


def test_ingest_package_same_version_different_content_conflicts(conn: sqlite3.Connection) -> None:
    """T-08, BR-22: 같은 버전인데 내용이 다르면 SpecVersionConflict(버전을 올려야 함)."""
    _ingest(conn, _files())
    before = _dump(conn)
    with pytest.raises(SpecVersionConflict):
        _ingest(conn, _files(fr1_title="바뀐 제목"))
    assert _dump(conn) == before


def test_ingest_package_new_version_links_prev_and_updates_items(conn: sqlite3.Connection) -> None:
    """T-08, BR-22: 새 버전은 새 문서 행(prev 연결), 항목 title 갱신, 링크는 중복 없이 재생성."""
    _ingest(conn, _files())
    old_id = conn.execute("SELECT id FROM spec_document WHERE kind='prd'").fetchone()[0]
    result = _ingest(conn, _files(prd_version="v0.5", fr1_title="새 제목"))
    assert result.skipped == 7
    rows = conn.execute(
        "SELECT id, version, prev_document_id FROM spec_document WHERE kind='prd' ORDER BY version"
    ).fetchall()
    assert [(r[1], r[2]) for r in rows] == [("v0.4", None), ("v0.5", old_id)]
    new_id = rows[1][0]
    item = conn.execute(
        "SELECT title, document_id FROM spec_item WHERE item_key='FR-01'"
    ).fetchone()
    assert tuple(item) == ("새 제목", new_id)
    assert conn.execute("SELECT COUNT(*) FROM spec_item").fetchone()[0] == 11
    assert len(_links(conn)) == 9
    assert conn.execute("SELECT COUNT(*) FROM trace_link").fetchone()[0] == 9
