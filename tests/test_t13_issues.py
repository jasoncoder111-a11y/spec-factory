"""T-13 이슈 생성·동기화·현황 서비스 테스트 (실제 SQLite, 가짜 IssueTracker).

관련: T-13, F-05, AC-05.1~05.5, F-14, AC-14.1, BR-05.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sf.adapters.store import SqliteIssueRepository, open_store
from sf.production.domain import PlanNotApproved, SpecCheckNotPassed
from sf.production.ports import TrackerUnavailable
from sf.production.services import plan_issues, status_summary, sync_issues

NOW = datetime(2027, 1, 12, 17, 40, 0, tzinfo=UTC)
PKG = "edu-record"

PLAN = """\
# 지어낸 실행계획

- [x] T-01 저장소 준비
  관련: F-01 · 의존: 없음 · 영역: pkg · 복잡도: 하
  - [x] 저장소가 있다
- [ ] T-02 모델 만들기
  관련: F-02, BR-05 · 의존: T-01 · 영역: db · 복잡도: 중
  - [ ] 마이그레이션이 통과한다
- [ ] T-03 API 만들기
  관련: F-03, AC-03.1 · 의존: T-01, T-02 · 영역: be · 복잡도: 상
  - [ ] 목록 API가 응답한다
"""


class FakeTracker:
    """메모리 IssueTracker. 호출을 기록한다."""

    def __init__(self, down: bool = False) -> None:
        self.issues: dict[int, dict[str, object]] = {}
        self.down = down
        self.created_calls = 0

    def create_issue(self, title: str, body: str, labels: list[str]) -> int:
        if self.down:
            raise TrackerUnavailable("연결 불가")
        self.created_calls += 1
        number = 100 + len(self.issues)
        self.issues[number] = {"title": title, "body": body, "labels": labels, "state": "open"}
        return number

    def issue_state(self, number: int) -> str:
        if self.down:
            raise TrackerUnavailable("연결 불가")
        return str(self.issues[number]["state"])

    def close_issue(self, number: int) -> None:
        if self.down:
            raise TrackerUnavailable("연결 불가")
        self.issues[number]["state"] = "closed"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "factory.db")
    yield c
    c.close()


def seed(
    conn: sqlite3.Connection,
    plan_status: str = "approved",
    checks: tuple[tuple[str, str], ...] = (("2027-01-10T09:00:00Z", "pass"),),
) -> None:
    """패키지·실행계획 문서·명세 점검 기록을 직접 넣는다. checks = (created_at, verdict)."""
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES (?,?,?,?)",
        ("pkg-1", "2027-01-04T09:00:00Z", PKG, "/tmp/edu-record"),
    )
    conn.execute(
        "INSERT INTO spec_document (id, created_at, package_id, kind, version, path,"
        " content_hash, status) VALUES (?,?,?,?,?,?,?,?)",
        (
            "doc-plan",
            "2027-01-04T09:00:00Z",
            "pkg-1",
            "plan",
            "v1",
            "docs/8-plan.md",
            "h",
            plan_status,
        ),
    )
    for n, (created, verdict) in enumerate(checks):
        conn.execute(
            "INSERT INTO spec_check (id, created_at, package_id, package_hash, verdict,"
            " violation_count, report_path) VALUES (?,?,?,?,?,?,?)",
            (f"chk-{n}", created, "pkg-1", "h", verdict, 0 if verdict == "pass" else 1, "r.json"),
        )


def rows(conn: sqlite3.Connection) -> list[tuple[str, int | None, str, str]]:
    cur = conn.execute("SELECT task_key, github_number, state, area FROM issue ORDER BY task_key")
    return [(str(a), b, str(c), str(d)) for a, b, c, d in cur.fetchall()]


def run_plan(conn: sqlite3.Connection, tracker: FakeTracker | None, dry_run: bool = False):  # type: ignore[no-untyped-def]
    return plan_issues(SqliteIssueRepository(conn), tracker, PKG, PLAN, dry_run=dry_run)


def run_sync(conn: sqlite3.Connection, tracker: FakeTracker):  # type: ignore[no-untyped-def]
    return sync_issues(SqliteIssueRepository(conn), tracker, PKG, NOW)


# --- BR-05: 점검 통과 + 승인된 계획에서만 -------------------------------------------------


def test_plan_issues_plan_not_approved_raises_and_creates_nothing(conn: sqlite3.Connection) -> None:
    """T-13, BR-05, 7-cli-spec: 실행계획이 승인되지 않으면 PlanNotApproved, 이슈 없음."""
    seed(conn, plan_status="draft")
    tracker = FakeTracker()
    with pytest.raises(PlanNotApproved):
        run_plan(conn, tracker)
    assert tracker.created_calls == 0
    assert rows(conn) == []


def test_plan_issues_without_spec_check_raises(conn: sqlite3.Connection) -> None:
    """T-13, BR-05: 명세 점검 기록이 없으면 SpecCheckNotPassed."""
    seed(conn, checks=())
    tracker = FakeTracker()
    with pytest.raises(SpecCheckNotPassed):
        run_plan(conn, tracker)
    assert tracker.created_calls == 0
    assert rows(conn) == []


def test_plan_issues_latest_spec_check_failed_raises(conn: sqlite3.Connection) -> None:
    """T-13, BR-05: 예전에 통과했어도 최신 점검이 fail 이면 막힌다."""
    seed(conn, checks=(("2027-01-09T09:00:00Z", "pass"), ("2027-01-11T09:00:00Z", "fail")))
    with pytest.raises(SpecCheckNotPassed):
        run_plan(conn, FakeTracker())
    assert rows(conn) == []


def test_plan_issues_latest_spec_check_passed_after_old_fail_ok(conn: sqlite3.Connection) -> None:
    """T-13, BR-05: 예전 fail 뒤 최신 점검이 pass 면 진행한다."""
    seed(conn, checks=(("2027-01-09T09:00:00Z", "fail"), ("2027-01-11T09:00:00Z", "pass")))
    assert run_plan(conn, FakeTracker()).created == 3


# --- AC-05.1~05.3: 1:1, 중복 없음, 본문 -----------------------------------------------------


def test_plan_issues_creates_one_issue_per_task_with_rows(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.1: T-xx 3개 → GitHub 이슈 3개, issue 행 3개(번호·영역·상태)."""
    seed(conn)
    tracker = FakeTracker()
    result = run_plan(conn, tracker)
    assert (result.created, result.skipped, result.local_only) == (3, 0, 0)
    assert len(tracker.issues) == 3
    assert rows(conn) == [
        ("T-01", 100, "done", "pkg"),
        ("T-02", 101, "waiting", "db"),
        ("T-03", 102, "waiting", "be"),
    ]


def test_plan_issues_rerun_creates_no_duplicates(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.1, AC-05.3: 다시 돌려도 이슈·행이 늘지 않고 모두 건너뜀."""
    seed(conn)
    tracker = FakeTracker()
    run_plan(conn, tracker)
    before = rows(conn)
    second = run_plan(conn, tracker)
    assert (second.created, second.skipped, second.local_only) == (0, 3, 0)
    assert len(tracker.issues) == 3
    assert tracker.created_calls == 3
    assert rows(conn) == before


def test_plan_issues_body_has_related_ids_and_labels(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.2: GitHub 이슈 제목은 'T-xx 제목' 꼴이고 본문에 관련 ID, 라벨에 영역."""
    seed(conn)
    tracker = FakeTracker()
    run_plan(conn, tracker)
    issue = tracker.issues[102]
    assert "T-03" in str(issue["title"])
    assert "API 만들기" in str(issue["title"])
    assert "F-03" in str(issue["body"])
    assert "AC-03.1" in str(issue["body"])
    assert "be" in list(issue["labels"])  # type: ignore[call-overload]


def test_plan_issues_records_dependencies(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.2: 의존 관계가 issue_dependency 에 (이슈, 선행 이슈)로 남는다."""
    seed(conn)
    run_plan(conn, FakeTracker())
    cur = conn.execute(
        "SELECT a.task_key, b.task_key FROM issue_dependency d"
        " JOIN issue a ON a.id = d.issue_id JOIN issue b ON b.id = d.depends_on_id"
        " ORDER BY 1, 2"
    )
    assert cur.fetchall() == [("T-02", "T-01"), ("T-03", "T-01"), ("T-03", "T-02")]


def test_plan_issues_rerun_keeps_dependencies_unchanged(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.3: 다시 돌려도 issue_dependency 행 수가 같다."""
    seed(conn)
    run_plan(conn, FakeTracker())
    run_plan(conn, FakeTracker())
    assert conn.execute("SELECT COUNT(*) FROM issue_dependency").fetchone()[0] == 3


def test_plan_issues_dry_run_changes_nothing(conn: sqlite3.Connection) -> None:
    """T-13, 7-cli-spec --dry-run: 만들 이슈 수만 알려 주고 DB·GitHub 는 그대로."""
    seed(conn)
    tracker = FakeTracker()
    result = run_plan(conn, tracker, dry_run=True)
    assert result.created == 3
    assert tracker.created_calls == 0
    assert rows(conn) == []


# --- AC-05.4: GitHub 없이 ----------------------------------------------------------------


def test_plan_issues_without_tracker_makes_local_rows_only(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.4: tracker 가 None 이면 github_number 없는 행만 만들고 local_only."""
    seed(conn)
    result = run_plan(conn, None)
    assert result.local_only == 3
    assert result.created == 0
    assert [r[1] for r in rows(conn)] == [None, None, None]


def test_plan_issues_tracker_unavailable_falls_back_to_local(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.4: 연결이 끊겨 있으면 예외 없이 로컬 행만 만든다."""
    seed(conn)
    result = run_plan(conn, FakeTracker(down=True))
    assert result.local_only == 3
    assert len(rows(conn)) == 3


def test_sync_after_local_plan_creates_missing_github_issues_once(
    conn: sqlite3.Connection,
) -> None:
    """T-13, AC-05.4·05.5: 로컬로 만든 행은 sync 가 이슈를 만들고, 다시 돌리면 0건."""
    seed(conn)
    run_plan(conn, None)
    tracker = FakeTracker()
    first = run_sync(conn, tracker)
    assert first.created == 3
    assert all(r[1] is not None for r in rows(conn))
    second = run_sync(conn, tracker)
    assert second.created == 0
    assert len(tracker.issues) == 3


def test_plan_issues_after_local_plan_does_not_duplicate_rows(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.3: 로컬로 만든 뒤 연결된 상태로 plan 해도 행은 3개."""
    seed(conn)
    run_plan(conn, None)
    run_plan(conn, FakeTracker())
    assert len(rows(conn)) == 3


# --- AC-05.5: sync 멱등 ------------------------------------------------------------------


def test_sync_closes_github_issue_of_done_task_then_noop(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.5: DB 가 done 이고 GitHub 가 open 이면 닫는다. 두 번째는 0건."""
    seed(conn)
    tracker = FakeTracker()
    run_plan(conn, tracker)  # T-01 은 done 으로 만들어졌고 GitHub 에서는 open
    first = run_sync(conn, tracker)
    assert first.closed == 1
    assert tracker.issues[100]["state"] == "closed"
    second = run_sync(conn, tracker)
    assert (second.created, second.closed) == (0, 0)
    assert second.conflicts == first.conflicts == []


def test_sync_conflict_when_github_closed_but_db_not_done(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.5, CL-1: GitHub 만 닫힌 이슈는 충돌 목록에 오르고 DB 상태는 그대로."""
    seed(conn)
    tracker = FakeTracker()
    run_plan(conn, tracker)
    tracker.issues[101]["state"] = "closed"  # T-02
    first = run_sync(conn, tracker)
    assert first.conflicts == ["T-02"]
    assert ("T-02", 101, "waiting", "db") in rows(conn)
    second = run_sync(conn, tracker)
    assert second.conflicts == ["T-02"]
    assert (second.created, second.closed) == (0, 0)
    assert ("T-02", 101, "waiting", "db") in rows(conn)


def test_sync_updates_synced_at_with_given_now(conn: sqlite3.Connection) -> None:
    """T-13, 7-cli-spec: sync 가 issue.synced_at 을 주입한 now 로 채운다."""
    seed(conn)
    tracker = FakeTracker()
    run_plan(conn, tracker)
    run_sync(conn, tracker)
    values = [r[0] for r in conn.execute("SELECT synced_at FROM issue").fetchall()]
    assert len(values) == 3
    assert all(v is not None and v.startswith("2027-01-12T17:40:00") for v in values)


def test_sync_repeated_runs_leave_database_identical(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.5: sync 를 여러 번 돌려도 issue 표 내용이 같다."""
    seed(conn)
    tracker = FakeTracker()
    run_plan(conn, tracker)
    run_sync(conn, tracker)
    snapshot = conn.execute("SELECT * FROM issue ORDER BY task_key").fetchall()
    for _ in range(3):
        run_sync(conn, tracker)
    assert conn.execute("SELECT * FROM issue ORDER BY task_key").fetchall() == snapshot


# --- AC-05.4, AC-14.1: status_summary (GitHub 없이 SQLite 만) ------------------------------


def test_status_summary_counts_by_area_and_state_without_github(conn: sqlite3.Connection) -> None:
    """T-13, AC-05.4, F-14: tracker 없이 영역×상태 개수와 문서별 상태를 돌려준다."""
    seed(conn)
    run_plan(conn, None)
    summary = status_summary(SqliteIssueRepository(conn), PKG)
    assert summary.documents == {"plan": "approved"}
    assert summary.issues["pkg"]["done"] == 1
    assert summary.issues["db"]["waiting"] == 1
    assert summary.issues["be"]["waiting"] == 1
    assert sum(sum(states.values()) for states in summary.issues.values()) == 3
