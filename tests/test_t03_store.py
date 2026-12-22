"""T-03 공장 SQLite 스키마와 저장소 어댑터 테스트.

관련: T-03, BR-15, BR-17, BR-20, NFR-15, ERD §4.1·§7.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from sf.adapters.store import SCHEMA_VERSION, SchemaVersionError, open_store

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00Z"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """새 저장소 연결(스키마 적용됨)."""
    c = open_store(tmp_path / "factory.db")
    yield c
    c.close()


def _ins(c: sqlite3.Connection, table: str, **cols: object) -> str:
    """id와 created_at을 채워 한 행을 넣고 id를 돌려준다."""
    row = dict(cols)
    row.setdefault("id", f"{table}-{len(cols)}-{abs(hash(tuple(cols.items()))) % 10**6}")
    if table != "domain_event":
        row.setdefault("created_at", NOW)
    names = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    c.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(row.values()))
    return str(row["id"])


def _package(c: sqlite3.Connection) -> str:
    return _ins(c, "spec_package", id="pkg1", name="demo", root_path="/tmp/demo")


def _approval(c: sqlite3.Connection, id_: str = "ap1", stage: str = "final") -> str:
    return _ins(
        c,
        "approval",
        id=id_,
        stage=stage,
        target_kind="commit",
        target_ref="abc123",
        target_hash="h1",
        approver="tester",
        decision="approved",
        decided_at=NOW,
    )


def _issue(c: sqlite3.Connection) -> str:
    pkg = _package(c)
    return _ins(c, "issue", id="is1", package_id=pkg, task_key="T-01", title="t", area="be")


def _attempt(c: sqlite3.Connection) -> str:
    return _ins(
        c,
        "attempt",
        id="at1",
        issue_id=_issue(c),
        seq=1,
        role="test",
        author="human",
        started_at=NOW,
    )


def _run(c: sqlite3.Connection) -> str:
    return _ins(
        c, "run", id="run1", run_key="RUN-20260101-1", kind="gate", device="d", started_at=NOW
    )


def _gate_result(c: sqlite3.Connection) -> str:
    return _ins(
        c,
        "gate_result",
        id="gr1",
        run_id=_run(c),
        attempt_id=_attempt(c),
        gate="issue",
        commit_sha="c1",
        verdict="pass",
    )


def _check_result(c: sqlite3.Connection) -> str:
    return _ins(
        c,
        "check_result",
        id="cr1",
        gate_result_id=_gate_result(c),
        check_no=1,
        check_name="ruff",
        tool="ruff",
        tool_version="1",
        verdict="pass",
        output_path="out.txt",
    )


def _event(c: sqlite3.Connection) -> str:
    return _ins(
        c,
        "domain_event",
        id="ev1",
        occurred_at=NOW,
        kind="k",
        aggregate="a",
        aggregate_id="a1",
        payload="{}",
    )


# --- 1. 스키마 적용 ---------------------------------------------------------


def test_open_store_new_file_applies_schema_user_version_1(conn: sqlite3.Connection) -> None:
    """T-03: 새 파일은 user_version 2(T-23에서 1 → 2), foreign_keys 켜짐."""
    assert SCHEMA_VERSION == 2
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_open_store_existing_file_reopens_with_foreign_keys_on(tmp_path: Path) -> None:
    """T-03: 있는 파일을 다시 열어도 foreign_keys가 켜진다."""
    path = tmp_path / "factory.db"
    open_store(path).close()
    c = open_store(path)
    try:
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert c.execute("PRAGMA user_version").fetchone()[0] == 2
    finally:
        c.close()


def test_schema_sql_adapter_copy_equals_docs_copy() -> None:
    """T-03, ERD §7: sf/adapters/schema.sql 은 docs/schema.sql 과 같다."""
    adapter = (ROOT / "sf" / "adapters" / "schema.sql").read_text(encoding="utf-8")
    docs = (ROOT / "docs" / "schema.sql").read_text(encoding="utf-8")
    assert adapter == docs


# --- 2. DB 제약 (ERD §4.1) --------------------------------------------------


@pytest.mark.parametrize("comment", [None, "", "   "])
def test_approval_rejected_without_reason_is_refused(
    conn: sqlite3.Connection, comment: str | None
) -> None:
    """T-03, BR-15, ERD §4.1: 사유 없는 반려는 거부된다."""
    with pytest.raises(sqlite3.IntegrityError):
        _ins(
            conn,
            "approval",
            stage="prd",
            target_kind="document",
            target_ref="d1",
            target_hash="h",
            approver="tester",
            decision="rejected",
            comment=comment,
            decided_at=NOW,
        )


def test_approval_rejected_with_reason_is_accepted(conn: sqlite3.Connection) -> None:
    """T-03, BR-15: 사유가 있는 반려는 저장된다(대조군)."""
    _ins(
        conn,
        "approval",
        id="rej1",
        stage="prd",
        target_kind="document",
        target_ref="d1",
        target_hash="h",
        approver="tester",
        decision="rejected",
        comment="범위가 모호함",
        decided_at=NOW,
    )


def _two_items(c: sqlite3.Connection) -> tuple[str, str]:
    pkg = _package(c)
    doc = _ins(
        c,
        "spec_document",
        id="doc1",
        package_id=pkg,
        kind="prd",
        version="v0.1",
        path="p",
        content_hash="h",
    )
    items = [
        _ins(
            c,
            "spec_item",
            id=f"it{n}",
            package_id=pkg,
            document_id=doc,
            item_key=f"BR-0{n}",
            kind="BR",
            title="t",
            content_hash="h",
        )
        for n in (1, 2)
    ]
    return items[0], items[1]


def test_trace_link_with_two_targets_is_refused(conn: sqlite3.Connection) -> None:
    """T-03, ERD §4.1: 대상이 둘(to_item_id, to_ref)인 추적 링크는 거부된다."""
    a, b = _two_items(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(
            conn,
            "trace_link",
            from_item_id=a,
            to_item_id=b,
            to_ref="ext",
            link_kind="derives",
            source="document",
        )


def test_trace_link_with_no_target_is_refused(conn: sqlite3.Connection) -> None:
    """T-03, ERD §4.1: 대상이 없는 추적 링크도 거부된다."""
    a, _ = _two_items(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(conn, "trace_link", from_item_id=a, link_kind="derives", source="document")


def test_trace_link_with_single_target_is_accepted(conn: sqlite3.Connection) -> None:
    """T-03, ERD §4.1: 대상이 하나면 저장된다(대조군)."""
    a, b = _two_items(conn)
    _ins(
        conn,
        "trace_link",
        id="tl1",
        from_item_id=a,
        to_item_id=b,
        link_kind="derives",
        source="document",
    )
    _ins(
        conn,
        "trace_link",
        id="tl2",
        from_item_id=a,
        to_ref="ext",
        link_kind="derives",
        source="document",
    )


def test_release_without_final_approval_is_refused(conn: sqlite3.Connection) -> None:
    """T-03, BR-17, ERD §4.1: final 승인 없는(NULL 또는 없는 id) 릴리스는 거부된다."""
    pkg = _package(conn)
    for n, ref in enumerate((None, "no-such-approval")):
        with pytest.raises(sqlite3.IntegrityError):
            _ins(
                conn,
                "release",
                id=f"rel-bad{n}",
                package_id=pkg,
                version="1.0.0",
                commit_sha="c1",
                final_approval_id=ref,
            )


def test_release_with_final_approval_is_accepted(conn: sqlite3.Connection) -> None:
    """T-03, BR-17: final 승인이 있으면 릴리스가 저장된다(대조군)."""
    pkg = _package(conn)
    ap = _approval(conn)
    _ins(
        conn,
        "release",
        id="rel1",
        package_id=pkg,
        version="1.0.0",
        commit_sha="c1",
        final_approval_id=ap,
    )


# --- 3. 보존 트리거 (BR-20) -------------------------------------------------


def _expect_refused(c: sqlite3.Connection, sql: str) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="BR-20"):
        c.execute(sql)


def test_attempt_delete_is_refused(conn: sqlite3.Connection) -> None:
    """T-03, BR-20: attempt 삭제 거부."""
    _attempt(conn)
    _expect_refused(conn, "DELETE FROM attempt")


def test_gate_result_delete_is_refused(conn: sqlite3.Connection) -> None:
    """T-03, BR-20: gate_result 삭제 거부."""
    _gate_result(conn)
    _expect_refused(conn, "DELETE FROM gate_result")


def test_check_result_delete_and_update_are_refused(conn: sqlite3.Connection) -> None:
    """T-03, BR-20: check_result 삭제·수정 거부."""
    _check_result(conn)
    _expect_refused(conn, "DELETE FROM check_result")
    _expect_refused(conn, "UPDATE check_result SET verdict = 'fail'")


def test_approval_delete_is_refused(conn: sqlite3.Connection) -> None:
    """T-03, BR-20: approval 삭제 거부."""
    _approval(conn)
    _expect_refused(conn, "DELETE FROM approval")


@pytest.mark.parametrize(
    "column_set",
    [
        "decision = 'rejected', comment = 'x'",
        "target_hash = 'zzz'",
        "approver = 'other'",
        "decided_at = 'later'",
    ],
)
def test_approval_update_other_than_invalidated_at_is_refused(
    conn: sqlite3.Connection, column_set: str
) -> None:
    """T-03, BR-20: approval 은 invalidated_at 외 열 수정이 거부된다."""
    _approval(conn)
    _expect_refused(conn, f"UPDATE approval SET {column_set}")


def test_approval_invalidated_at_null_to_value_is_allowed(conn: sqlite3.Connection) -> None:
    """T-03, BR-20, BR-14: approval.invalidated_at 기록(NULL→값)만 허용된다."""
    _approval(conn)
    conn.execute("UPDATE approval SET invalidated_at = ?", (NOW,))
    assert conn.execute("SELECT invalidated_at FROM approval").fetchone()[0] == NOW


def test_domain_event_delete_and_update_are_refused(conn: sqlite3.Connection) -> None:
    """T-03, BR-20: domain_event 삭제·수정 거부."""
    _event(conn)
    _expect_refused(conn, "DELETE FROM domain_event")
    _expect_refused(conn, "UPDATE domain_event SET kind = 'other'")


# --- 4. 버전 불일치 (NFR-15, ERD §7) ----------------------------------------


def _db_with_version(path: Path, version: int) -> None:
    c = open_store(path)
    c.execute(f"PRAGMA user_version = {version}")
    c.close()


def test_open_store_version_mismatch_raises_with_current_and_expected(tmp_path: Path) -> None:
    """T-03, NFR-15: user_version이 다르면 SchemaVersionError(현재값·기대값 포함)."""
    path = tmp_path / "factory.db"
    _db_with_version(path, 99)
    with pytest.raises(SchemaVersionError) as info:
        open_store(path)
    assert "99" in str(info.value)
    assert str(SCHEMA_VERSION) in str(info.value)


def test_main_version_mismatch_exits_3_with_guidance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-03, NFR-15, ERD §7: 종료 코드 3, [실패] 줄, 기대 버전, 마지막 줄 다음:."""
    from sf.cli import main

    path = tmp_path / "factory.db"
    _db_with_version(path, 99)
    monkeypatch.setenv("SF_DB", str(path))
    code = main([])
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert code == 3
    assert "[실패]" in out
    assert "99" in out
    assert str(SCHEMA_VERSION) in out
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert lines[-1].startswith("다음:")


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_approval_finding_not_applied_without_reason_is_refused(
    conn: sqlite3.Connection, reason: str | None
) -> None:
    """T-03, AC-09.5, ERD §4.1: 반영 안 한 지적은 사유가 필수다(NULL 포함)."""
    ap = _approval(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(
            conn,
            "approval_finding",
            id="f1",
            approval_id=ap,
            finding_text="지적",
            decision="not_applied",
            reason=reason,
        )


def test_approval_finding_not_applied_with_reason_is_accepted(conn: sqlite3.Connection) -> None:
    """T-03, AC-09.5: 사유가 있으면 저장된다(대조군)."""
    ap = _approval(conn)
    _ins(
        conn,
        "approval_finding",
        id="f1",
        approval_id=ap,
        finding_text="지적",
        decision="not_applied",
        reason="범위 밖",
    )


@pytest.mark.parametrize("comment", [None, "", "   "])
def test_check_item_skipped_without_comment_is_refused(
    conn: sqlite3.Connection, comment: str | None
) -> None:
    """T-03, BR-16, ERD §4.1: 건너뛴 수동 확인 항목은 의견이 필수다(NULL 포함)."""
    ap = _approval(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(
            conn,
            "approval_check_item",
            id="c1",
            approval_id=ap,
            item_no=1,
            item_text="항목",
            result="skipped",
            comment=comment,
        )


def test_check_item_skipped_with_comment_is_accepted(conn: sqlite3.Connection) -> None:
    """T-03, BR-16: 의견이 있으면 저장된다(대조군)."""
    ap = _approval(conn)
    _ins(
        conn,
        "approval_check_item",
        id="c1",
        approval_id=ap,
        item_no=1,
        item_text="항목",
        result="skipped",
        comment="다음 릴리스에서 확인",
    )
