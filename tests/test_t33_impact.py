"""T-33 영향 범위 조회·영향 후보 이슈화 서비스 테스트 (실제 SQLite, 가짜 IssueTracker).

관련: T-33, F-18, AC-18.1, AC-18.2, AC-18.3, WF-F10, SC-07, BR-05.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.

추적 그래프(from → to, "from 이 to 를 참조한다"):
  US-01→FR-01, T-05→FR-01, WF-01→US-01, T-06→WF-01, FR-01→T-06(순환),
  T-07→FR-02(영향 없음). 코드·테스트 링크는 to_ref.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from sf.adapters.store import SqliteIssueRepository, SqliteSpecRepository, open_store
from sf.production.domain import PlanNotApproved, SpecCheckNotPassed
from sf.production.ports import TrackerUnavailable
from sf.production.services import plan_from_impact
from sf.spec.domain import UnknownSpecItem
from sf.spec.services import Impact, impact_of

PKG = "edu-record"
TS = "2027-02-01T09:00:00Z"
PLAN = """\
# 지어낸 실행계획

- [ ] T-05 목록 API
  관련: FR-01 · 의존: 없음 · 영역: be · 복잡도: 중
  - [ ] 응답한다
- [ ] T-06 목록 화면
  관련: WF-01 · 의존: T-05 · 영역: fe · 복잡도: 중
  - [ ] 보인다
- [ ] T-07 다른 기능
  관련: FR-02 · 의존: 없음 · 영역: be · 복잡도: 하
  - [ ] 된다
"""
KEYS = ["FR-01", "FR-02", "US-01", "WF-01", "T-05", "T-06", "T-07"]
LINKS = [
    ("US-01", "FR-01"),
    ("T-05", "FR-01"),
    ("WF-01", "US-01"),
    ("T-06", "WF-01"),
    ("FR-01", "T-06"),
    ("T-07", "FR-02"),
]
REFS = [
    ("T-05", "implements", "sf/lists/api.py:10"),
    ("T-06", "implements", "sf/lists/screen.py:5"),
    ("T-06", "tests", "tests/test_screen.py:3"),
    ("FR-01", "tests", "tests/test_fr01.py:1"),
    ("T-07", "implements", "sf/other/unrelated.py:9"),
]


class FakeTracker:
    """메모리 IssueTracker."""

    def __init__(self, down: bool = False) -> None:
        self.numbers: list[int] = []
        self.down = down

    def create_issue(self, title: str, body: str, labels: list[str]) -> int:
        if self.down:
            raise TrackerUnavailable("연결 불가")
        number = 200 + len(self.numbers)
        self.numbers.append(number)
        return number

    def issue_state(self, number: int) -> str:
        return "open"

    def close_issue(self, number: int) -> None:
        return None


def _kind(key: str) -> str:
    return key.rsplit("-", 1)[0]


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "factory.db")
    c.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES (?,?,?,?)",
        ("pkg-1", TS, PKG, "/tmp/edu-record"),
    )
    c.execute(
        "INSERT INTO spec_document (id, created_at, package_id, kind, version, path,"
        " content_hash, status) VALUES (?,?,?,?,?,?,?,?)",
        ("doc-1", TS, "pkg-1", "plan", "v1", "docs/8-plan.md", "h", "approved"),
    )
    c.execute(
        "INSERT INTO spec_check (id, created_at, package_id, package_hash, verdict,"
        " violation_count, report_path) VALUES (?,?,?,?,?,?,?)",
        ("chk-1", TS, "pkg-1", "h", "pass", 0, "r.json"),
    )
    for key in KEYS:
        c.execute(
            "INSERT INTO spec_item (id, created_at, package_id, document_id, item_key, kind,"
            " title, content_hash, line) VALUES (?,?,?,?,?,?,?,?,?)",
            (f"it-{key}", TS, "pkg-1", "doc-1", key, _kind(key), f"{key} 제목", "h", 1),
        )
    for n, (src, dst) in enumerate(LINKS):
        c.execute(
            "INSERT INTO trace_link (id, created_at, from_item_id, to_item_id, link_kind, source)"
            " VALUES (?,?,?,?,?,?)",
            (f"ln-{n}", TS, f"it-{src}", f"it-{dst}", "derives", "document"),
        )
    for n, (src, kind, ref) in enumerate(REFS):
        c.execute(
            "INSERT INTO trace_link (id, created_at, from_item_id, to_ref, link_kind, source)"
            " VALUES (?,?,?,?,?,?)",
            (f"rf-{n}", TS, f"it-{src}", ref, kind, "code_comment"),
        )
    yield c
    c.close()


def _add_issue(conn: sqlite3.Connection, key: str, number: int | None, state: str) -> None:
    conn.execute(
        "INSERT INTO issue (id, created_at, package_id, task_key, github_number, title, area,"
        " state, retry_count) VALUES (?,?,?,?,?,?,?,?,?)",
        (f"is-{key}", TS, "pkg-1", key, number, f"{key} 제목", "be", state, 1),
    )


def _all_issues(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    return conn.execute("SELECT * FROM issue ORDER BY task_key").fetchall()


def _impact(conn: sqlite3.Connection, key: str, depth: int | None = None) -> Impact:
    return impact_of(SqliteSpecRepository(conn), PKG, key, depth)


def test_impact_follows_links_downstream_and_excludes_start(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.1, WF-F10: 하류로 따라가 닿는 항목만 모으고 시작 항목은 뺀다 (순환 안전)."""
    result = _impact(conn, "FR-01")
    assert result.item_key == "FR-01"
    assert result.title == "FR-01 제목"
    assert result.items == [("US-01", "US"), ("WF-01", "WF"), ("T-05", "T"), ("T-06", "T")]
    assert "FR-02" not in [k for k, _ in result.items]
    assert "T-07" not in [k for k, _ in result.items]


def test_impact_matches_trace_table(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.1: 결과가 trace_link 를 독립적으로 재귀 조회한 추적표와 같다."""
    rows = conn.execute(
        "WITH RECURSIVE r(id) AS (SELECT id FROM spec_item WHERE item_key='FR-01'"
        " UNION SELECT l.from_item_id FROM trace_link l JOIN r ON l.to_item_id = r.id)"
        " SELECT i.item_key FROM spec_item i JOIN r ON r.id = i.id WHERE i.item_key <> 'FR-01'"
    ).fetchall()
    assert sorted(k for (k,) in rows) == sorted(k for k, _ in _impact(conn, "FR-01").items)


def test_impact_lists_code_and_tests_from_affected_items(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.1: implements 는 코드, tests 는 테스트(시작 항목 포함), to_ref 그대로."""
    result = _impact(conn, "FR-01")
    assert sorted(result.code) == ["sf/lists/api.py:10", "sf/lists/screen.py:5"]
    assert sorted(result.tests) == ["tests/test_fr01.py:1", "tests/test_screen.py:3"]
    assert "sf/other/unrelated.py:9" not in result.code


def test_impact_tasks_are_affected_t_items_only(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.2: 다시 할 작업 후보는 영향 항목 중 T 뿐이다."""
    assert _impact(conn, "FR-01").tasks == ["T-05", "T-06"]


def test_impact_depth_one_limits_to_direct_links(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.1: --depth 1 이면 한 단계만. 코드도 그 범위(시작 항목 포함)만."""
    result = _impact(conn, "FR-01", depth=1)
    assert result.items == [("US-01", "US"), ("T-05", "T")]
    assert result.tasks == ["T-05"]
    assert result.code == ["sf/lists/api.py:10"]
    assert result.tests == ["tests/test_fr01.py:1"]


def test_impact_cycle_terminates_and_start_not_listed(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.1: 순환(FR-01→T-06→WF-01→US-01→FR-01)에서도 끝나고 자신을 넣지 않는다."""
    result = _impact(conn, "T-06")
    assert result.items == [("FR-01", "FR"), ("US-01", "US"), ("WF-01", "WF"), ("T-05", "T")]


def test_impact_without_downstream_is_empty(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.1: 닿는 곳이 없으면 모두 빈 목록."""
    result = _impact(conn, "T-07")
    assert (result.items, result.tasks, result.tests) == ([], [], [])
    assert result.code == ["sf/other/unrelated.py:9"]


def test_impact_unknown_id_raises(conn: sqlite3.Connection) -> None:
    """T-33, 7-cli-spec `sf impact`: 없는 ID 는 UnknownSpecItem."""
    with pytest.raises(UnknownSpecItem):
        _impact(conn, "BR-99")


def test_plan_from_impact_creates_only_missing_targets(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.3: issue 행이 없는 대상 T 는 새로 만들고, 대상이 아닌 T-06 은 만들지 않는다."""
    tracker = FakeTracker()
    result = plan_from_impact(SqliteIssueRepository(conn), tracker, PKG, PLAN, ["T-05"])
    assert result.created == 1
    rows = conn.execute("SELECT task_key, github_number, state FROM issue").fetchall()
    assert [tuple(r) for r in rows] == [("T-05", 200, "waiting")]
    assert len(tracker.numbers) == 1


def test_plan_from_impact_rework_replaces_number_and_leaves_others_untouched(
    conn: sqlite3.Connection,
) -> None:
    """T-33, AC-18.2, AC-18.3: 있던 T-05 는 새 이슈 번호·waiting, 비대상 행은 전체 불변."""
    _add_issue(conn, "T-05", 11, "done")
    _add_issue(conn, "T-06", 12, "review")
    _add_issue(conn, "T-07", 13, "in_progress")
    before = {r[3]: r for r in _all_issues(conn)}
    tracker = FakeTracker()
    plan_from_impact(SqliteIssueRepository(conn), tracker, PKG, PLAN, ["T-05"])
    after = {r[3]: r for r in _all_issues(conn)}
    assert after["T-06"] == before["T-06"]
    assert after["T-07"] == before["T-07"]
    row = conn.execute("SELECT github_number, state FROM issue WHERE task_key='T-05'").fetchone()
    assert tuple(row) == (200, "waiting")
    assert len(tracker.numbers) == 1


def test_plan_from_impact_offline_clears_number_and_counts_local_only(
    conn: sqlite3.Connection,
) -> None:
    """T-33, AC-18.3: tracker 가 없거나 끊기면 번호 NULL·waiting, local_only 증가."""
    _add_issue(conn, "T-05", 11, "done")
    _add_issue(conn, "T-06", 12, "done")
    result = plan_from_impact(SqliteIssueRepository(conn), None, PKG, PLAN, ["T-05"])
    assert result.local_only == 1
    row = conn.execute("SELECT github_number, state FROM issue WHERE task_key='T-05'").fetchone()
    assert tuple(row) == (None, "waiting")
    down = plan_from_impact(
        SqliteIssueRepository(conn), FakeTracker(down=True), PKG, PLAN, ["T-06"]
    )
    assert down.local_only == 1
    row = conn.execute("SELECT github_number, state FROM issue WHERE task_key='T-06'").fetchone()
    assert tuple(row) == (None, "waiting")


def test_plan_from_impact_ignores_keys_not_in_plan_targets(conn: sqlite3.Connection) -> None:
    """T-33, AC-18.2: 빈 후보면 아무 행도 만들지 않고 tracker 도 부르지 않는다."""
    tracker = FakeTracker()
    result = plan_from_impact(SqliteIssueRepository(conn), tracker, PKG, PLAN, [])
    assert result.created == 0
    assert _all_issues(conn) == []
    assert tracker.numbers == []


def test_plan_from_impact_requires_approved_plan(conn: sqlite3.Connection) -> None:
    """T-33, BR-05: 계획이 승인되지 않았으면 plan_issues 와 같이 PlanNotApproved."""
    conn.execute("UPDATE spec_document SET status='draft'")
    with pytest.raises(PlanNotApproved):
        plan_from_impact(SqliteIssueRepository(conn), FakeTracker(), PKG, PLAN, ["T-05"])
    assert _all_issues(conn) == []


def test_plan_from_impact_requires_passing_check(conn: sqlite3.Connection) -> None:
    """T-33, BR-05: 최신 점검이 실패면 SpecCheckNotPassed."""
    conn.execute("UPDATE spec_check SET verdict='fail', violation_count=1")
    with pytest.raises(SpecCheckNotPassed):
        plan_from_impact(SqliteIssueRepository(conn), FakeTracker(), PKG, PLAN, ["T-05"])
