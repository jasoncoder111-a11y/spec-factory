"""T-23 공장 DB 스키마 v1 → v2 업그레이드 테스트 (gate_result.gate 에 'e2e').

관련: T-23, BR-20, NFR-15, ERD §4.1·§7.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.

인터페이스: `sf.adapters.store.SCHEMA_VERSION == 2`, `open_store(path)` 가 v1 파일을 만나면
`<파일>.v1.bak` 으로 복사한 뒤 데이터를 보존해 v2 로 올린다(트리거·인덱스·FK 유지).
0 이나 3 이상은 `SchemaVersionError`(현재값·기대값 포함), 이때 백업을 만들지 않는다.
v1 DB 는 현재 schema.sql 에서 'e2e' 허용과 user_version 만 되돌려 만든다.
"""

from __future__ import annotations

import re
import sqlite3
from importlib.resources import files
from pathlib import Path

import pytest

from sf.adapters.store import SCHEMA_VERSION, SchemaVersionError, open_store

NOW = "2027-02-03T04:00:00Z"
TABLES = ("run", "gate_result", "check_result", "spec_package", "domain_event")


def _v1_schema() -> str:
    text = files("sf.adapters").joinpath("schema.sql").read_text(encoding="utf-8")
    text = re.sub(r"user_version = \d+", "user_version = 1", text)
    return text.replace(",'e2e'", "")


def _make_v1(path: Path) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.executescript(_v1_schema())
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "INSERT INTO run (id, created_at, run_key, kind, device, commit_sha, started_at, "
        "ended_at, verdict) VALUES ('r1', ?, 'RUN-20270101-1', 'gate', 'mac', 'abc', ?, ?, 'pass')",
        (NOW, NOW, NOW),
    )
    conn.execute(
        "INSERT INTO gate_result (id, created_at, run_id, attempt_id, gate, commit_sha, verdict) "
        "VALUES ('g1', ?, 'r1', NULL, 'backend', 'abc', 'pass')",
        (NOW,),
    )
    conn.execute(
        "INSERT INTO check_result (id, created_at, gate_result_id, check_no, check_name, tool, "
        "tool_version, verdict, metric, output_path) "
        "VALUES ('c1', ?, 'g1', 1, '테스트', 'pytest', '8.3', 'pass', '12개 통과', 'out/1.txt')",
        (NOW,),
    )
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES ('p1', ?, 'edu', '/x')",
        (NOW,),
    )
    conn.execute(
        "INSERT INTO domain_event (id, occurred_at, kind, aggregate, aggregate_id, payload) "
        "VALUES ('e1', ?, 'k', 'a', 'a1', '{}')",
        (NOW,),
    )
    conn.close()


def _dump(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in TABLES}


def _objects(conn: sqlite3.Connection, kind: str) -> list[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = ? ORDER BY name", (kind,))
    return [str(r[0]) for r in rows if not str(r[0]).startswith("sqlite_")]


def _insert_e2e_gate(conn: sqlite3.Connection, run_id: str = "r1") -> None:
    conn.execute(
        "INSERT INTO gate_result (id, created_at, run_id, attempt_id, gate, commit_sha, verdict) "
        "VALUES ('g2', ?, ?, NULL, 'e2e', 'abc', 'pass')",
        (NOW, run_id),
    )


def test_schema_version_is_2_and_new_db_allows_e2e(tmp_path: Path) -> None:
    """T-23: 새 DB 는 user_version 2 이고 gate='e2e' 행을 받는다."""
    assert SCHEMA_VERSION == 2
    conn = open_store(tmp_path / "new.db")
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        conn.execute(
            "INSERT INTO run (id, created_at, run_key, kind, device, started_at) "
            "VALUES ('r1', ?, 'RUN-1', 'gate', 'mac', ?)",
            (NOW, NOW),
        )
        _insert_e2e_gate(conn)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO gate_result (id, created_at, run_id, gate, commit_sha, verdict) "
                "VALUES ('g3', ?, 'r1', 'other', 'abc', 'pass')",
                (NOW,),
            )
    finally:
        conn.close()


def test_the_v1_fixture_really_rejects_e2e(tmp_path: Path) -> None:
    """시험 도구 확인: 만든 v1 DB 는 user_version 1 이고 'e2e' 를 거부한다."""
    path = tmp_path / "v1.db"
    _make_v1(path)
    raw = sqlite3.connect(path, isolation_level=None)
    try:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            _insert_e2e_gate(raw)
    finally:
        raw.close()


def test_open_store_upgrades_v1_keeping_data(tmp_path: Path) -> None:
    """T-23, NFR-15: v1 을 열면 v2 로 올라가고 모든 행이 그대로, 이제 'e2e' 가 들어간다."""
    path = tmp_path / "factory.db"
    _make_v1(path)
    raw = sqlite3.connect(path)
    before = _dump(raw)
    raw.close()
    conn = open_store(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert _dump(conn) == before
        _insert_e2e_gate(conn)
        assert conn.execute("SELECT gate FROM gate_result ORDER BY gate").fetchall() == [
            ("backend",), ("e2e",)]  # fmt: skip
    finally:
        conn.close()


def test_open_store_upgrade_leaves_v1_backup(tmp_path: Path) -> None:
    """T-23: 올리기 전 파일을 <파일>.v1.bak 으로 복사해 둔다. 두 번째 열기는 바꾸지 않는다."""
    path = tmp_path / "factory.db"
    _make_v1(path)
    open_store(path).close()
    backup = tmp_path / "factory.db.v1.bak"
    assert backup.is_file()
    raw = sqlite3.connect(backup)
    try:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 1
        assert raw.execute("SELECT count(*) FROM check_result").fetchone() == (1,)
    finally:
        raw.close()
    stamp = backup.stat().st_mtime_ns
    open_store(path).close()
    assert backup.stat().st_mtime_ns == stamp
    assert sorted(p.name for p in tmp_path.glob("factory.db*") if p.suffix == ".bak") == [
        "factory.db.v1.bak"]  # fmt: skip


def test_upgrade_keeps_triggers_indexes_and_tables(tmp_path: Path) -> None:
    """T-23, BR-20: 올린 DB 의 표·트리거·인덱스 목록이 새 DB 와 같고 트리거는 8개."""
    old = tmp_path / "old.db"
    _make_v1(old)
    upgraded = open_store(old)
    fresh = open_store(tmp_path / "fresh.db")
    try:
        for kind in ("table", "trigger", "index"):
            assert _objects(upgraded, kind) == _objects(fresh, kind), kind
        assert len(_objects(upgraded, "trigger")) == 8
    finally:
        upgraded.close()
        fresh.close()


def test_upgraded_db_still_refuses_deletes_and_updates(tmp_path: Path) -> None:
    """T-23, BR-20: 올린 뒤에도 gate_result·check_result 삭제와 check_result 수정이 거부된다."""
    path = tmp_path / "factory.db"
    _make_v1(path)
    conn = open_store(path)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="BR-20"):
            conn.execute("DELETE FROM gate_result WHERE id = 'g1'")
        with pytest.raises(sqlite3.DatabaseError, match="BR-20"):
            conn.execute("DELETE FROM check_result WHERE id = 'c1'")
        with pytest.raises(sqlite3.DatabaseError, match="BR-20"):
            conn.execute("UPDATE check_result SET verdict = 'fail' WHERE id = 'c1'")
        with pytest.raises(sqlite3.DatabaseError, match="BR-20"):
            conn.execute("DELETE FROM domain_event WHERE id = 'e1'")
    finally:
        conn.close()


def test_upgraded_db_keeps_foreign_key_integrity(tmp_path: Path) -> None:
    """T-23: foreign_key_check 가 비고, 없는 run 참조와 참조된 run 삭제는 거부."""
    path = tmp_path / "factory.db"
    _make_v1(path)
    conn = open_store(path)
    try:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        with pytest.raises(sqlite3.IntegrityError):
            _insert_e2e_gate(conn, run_id="no-such-run")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM run WHERE id = 'r1'")
        fks = conn.execute("PRAGMA foreign_key_list(check_result)").fetchall()
        assert [r[2] for r in fks] == ["gate_result"]
    finally:
        conn.close()


@pytest.mark.parametrize("version", [0, 3, 99])
def test_open_store_other_versions_still_raise(tmp_path: Path, version: int) -> None:
    """T-23, NFR-15: 1 과 2 말고는 SchemaVersionError, 백업도 만들지 않는다."""
    path = tmp_path / "factory.db"
    open_store(path).close()
    raw = sqlite3.connect(path, isolation_level=None)
    raw.execute(f"PRAGMA user_version = {version}")
    raw.close()
    with pytest.raises(SchemaVersionError) as info:
        open_store(path)
    assert info.value.current == version and info.value.expected == 2
    assert not list(tmp_path.glob("*.bak"))
