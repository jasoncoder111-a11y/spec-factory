"""T-22 backend 승인 무효: 승인한 커밋 뒤로 main 에서 바뀐 파일로 판단한다.

관련: T-22, F-06, F-09, AC-06.1, AC-09.3, BR-09, BR-14, BR-20.
값은 모두 지어낸 고정값이고 git 은 임시 저장소다.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.git import GitWorkspace
from sf.adapters.process import run_in
from sf.adapters.store import SqliteApprovalRepository, SqliteRunRepository, open_store
from sf.approval.domain import backend_changes
from sf.approval.ports import HistoryUnavailable
from sf.approval.services import invalidate_backend
from sf.production.domain import blocked_fe_count, resumable_issue_ids
from sf.production.ports import RunIssue
from tests.test_t14_run import PLAN, FakeWorkspace, World, _seed, _world

NOW = datetime(2027, 2, 1, 9, 0, tzinfo=UTC)
PKG = "edu-record"
MODELS = "backend/apps/records/models.py"
VIEWS = "backend/apps/records/views.py"
REAPPROVE = "sf gate backend 후 sf approve backend"
GIT_USER = ["-c", "user.email=sf@example.invalid", "-c", "user.name=sf"]


# ---------------------------------------------------------------- 분류 (순수 함수)


@pytest.mark.parametrize(
    "path",
    [
        VIEWS,
        "backend/apps/records/urls.py",
        "backend/apps/records/selectors.py",
        "backend/apps/other/views.py",
        "backend/apps/core/selectors.py",
        "backend/config/urls.py",
        "backend/apps/records/tests/test_views.py",
        "backend/apps/records/tests/unit/data/sample.json",
        "frontend/templates/records/list.html",
        "docs/4-wireframes.md",
        "docs/frontend-integration.md",
        "packaging/launcher.py",
        "backend-notes.md",
        "sf.toml",
    ],
)
def test_kept_and_unrelated_files(path: str) -> None:
    assert backend_changes([path]) == ()


@pytest.mark.parametrize(
    "path",
    [
        MODELS,
        "backend/apps/records/migrations/0002_note.py",
        "backend/apps/records/domain.py",
        "backend/apps/records/services.py",
        "backend/apps/records/serializers.py",
        "backend/apps/records/admin.py",
        "backend/apps/records/excel/views.py",
        "backend/apps/records/api/urls.py",
        "backend/apps/records/views/__init__.py",
        "backend/apps/records/views.pyi",
        "backend/apps/records/tests",
        "backend/apps/records/brand_new.py",
        "backend/apps/views.py",
        "backend/apps/tests/test_x.py",
        "backend/config/settings.py",
        "backend/config/records/urls.py",
        "backend/requirements.txt",
        "backend/.importlinter",
        "backend/tests/test_e2e.py",
        "backend/x/backend/apps/records/views.py",
        "backend",
        "docs/7-swagger.json",
    ],
)
def test_invalidating_files(path: str) -> None:
    assert backend_changes([path]) == (path,)


def test_only_invalidating_files_are_reported_sorted() -> None:
    files = [VIEWS, "docs/7-swagger.json", MODELS, "README.md", MODELS]
    assert backend_changes(files) == (MODELS, "docs/7-swagger.json")


# ---------------------------------------------------------------- 유스케이스 (실제 SQLite)


@dataclass
class StubHistory:
    files: tuple[str, ...] = ()
    error: str | None = None
    calls: int = 0

    def changed_since(self, commit: str) -> tuple[str, ...]:
        self.calls += 1
        if self.error:
            raise HistoryUnavailable(self.error)
        return self.files


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_store(tmp_path / "unit.db")
    yield connection
    connection.close()


def _approval(
    conn: sqlite3.Connection,
    key: str,
    commit: str = "c" * 40,
    decision: str = "approved",
    invalidated: str | None = None,
) -> None:
    moment = f"2027-01-20T00:00:0{key[-1]}+00:00"
    conn.execute(
        "INSERT INTO approval (id, created_at, stage, target_kind, target_ref, target_hash,"
        " approver, decision, comment, decided_at, invalidated_at)"
        " VALUES (?, ?, 'backend', 'commit', ?, 'tree', '이품질', ?, '의견', ?, ?)",
        (key, moment, commit, decision, moment, invalidated),
    )


def _invalidated(conn: sqlite3.Connection) -> dict[str, str | None]:
    return dict(conn.execute("SELECT id, invalidated_at FROM approval").fetchall())


def _check(conn: sqlite3.Connection, history: StubHistory) -> Any:
    return invalidate_backend(SqliteApprovalRepository(conn), history, lambda: NOW)


def test_changed_backend_marks_approval_and_keeps_record(conn: sqlite3.Connection) -> None:
    _approval(conn, "a1")
    result = _check(conn, StubHistory((VIEWS, MODELS)))
    assert (result.commit, result.files, result.reason) == ("c" * 40, (MODELS,), None)
    assert _invalidated(conn) == {"a1": NOW.isoformat()}
    assert not SqliteRunRepository(conn).backend_approved()
    assert _check(conn, StubHistory((MODELS,))) is None  # 이미 무효면 다시 알리지 않는다


def test_kept_files_leave_approval_valid(conn: sqlite3.Connection) -> None:
    _approval(conn, "a1")
    assert _check(conn, StubHistory((VIEWS, "frontend/a.html"))) is None
    assert SqliteRunRepository(conn).backend_approved()


def test_unreadable_history_invalidates_with_reason(conn: sqlite3.Connection) -> None:
    _approval(conn, "a1")
    result = _check(conn, StubHistory(error="커밋 없음"))
    assert (result.files, result.reason) == ((), "커밋 없음")
    assert not SqliteRunRepository(conn).backend_approved()


def test_rejected_and_already_invalid_records_are_untouched(conn: sqlite3.Connection) -> None:
    _approval(conn, "a1", invalidated="2027-01-21T00:00:00+00:00")
    _approval(conn, "a2", decision="rejected")
    history = StubHistory((MODELS,))
    assert _check(conn, history) is None
    assert history.calls == 0
    assert _invalidated(conn) == {"a1": "2027-01-21T00:00:00+00:00", "a2": None}


def test_older_approval_does_not_come_back(conn: sqlite3.Connection) -> None:
    """최신 승인이 무효면 그 앞 승인도 무효로 한다. 남겨 두면 앞 승인이 되살아난다."""
    _approval(conn, "a1")
    _approval(conn, "a2", decision="rejected")
    _approval(conn, "a3")
    assert _check(conn, StubHistory((MODELS,))) is not None
    assert _invalidated(conn) == {"a1": NOW.isoformat(), "a2": None, "a3": NOW.isoformat()}
    assert not SqliteRunRepository(conn).backend_approved()


def test_interrupted_fe_issue_waits_without_approval() -> None:
    """BR-09: 끊긴 화면 이슈도 승인이 무효면 잇지 않고, 기다리는 수에 넣는다."""
    issues = [
        RunIssue("i1", "T-01", 11, "화면", "fe", "in_progress"),
        RunIssue("i2", "T-02", 12, "API", "be", "in_progress"),
    ]
    assert resumable_issue_ids(issues, backend_approved=False) == ["i2"]
    assert resumable_issue_ids(issues, backend_approved=True) == ["i1", "i2"]
    assert blocked_fe_count(issues, {}, False) == 1
    assert blocked_fe_count(issues, {}, True) == 0


# ---------------------------------------------------------------- 실제 git


def _git(root: Path, *args: str) -> str:
    result = run_in(["git", *GIT_USER, *args], root)
    result.check_returncode()
    return result.stdout.strip()


def _commit(root: Path, files: dict[str, str], message: str = "작업") -> str:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", message)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "work" / PKG
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _commit(
        root,
        {
            "sf.toml": f'[project]\nname = "{PKG}"\n',
            ".gitignore": ".sf/\n",
            "docs/8-plan.md": PLAN,
            MODELS: "# 모델\nA = 1\nB = 2\n",
            VIEWS: "# 뷰\n",
        },
        "처음",
    )
    return root


def test_changed_since_lists_main_changes_only(repo: Path) -> None:
    approved = _git(repo, "rev-parse", "HEAD")
    git = GitWorkspace(repo)
    assert git.changed_since(approved) == ()
    _git(repo, "checkout", "-qb", "feature-12")
    _commit(repo, {MODELS: "# 바뀐 모델\n", "backend/apps/records/새 파일.py": "x\n"})
    (repo / VIEWS).write_text("# 커밋 안 함\n", encoding="utf-8")
    assert git.changed_since(approved) == ()  # 작업 브랜치와 작업 폴더는 보지 않는다
    _git(repo, "checkout", "-q", "--", VIEWS)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "병합", "feature-12")
    assert set(git.changed_since(approved)) == {MODELS, "backend/apps/records/새 파일.py"}


def test_rename_reports_old_and_new_names(repo: Path) -> None:
    """models.py 를 유지 파일로 옮겨도 옛 이름으로 무효가 된다 (diff.renames 설정과 무관)."""
    approved = _git(repo, "rev-parse", "HEAD")
    _git(repo, "config", "diff.renames", "true")
    _git(repo, "mv", MODELS, "backend/apps/records/selectors.py")
    _commit(repo, {})
    changed = GitWorkspace(repo).changed_since(approved)
    assert set(changed) == {MODELS, "backend/apps/records/selectors.py"}
    assert backend_changes(changed) == (MODELS,)


def test_approval_ahead_of_main_is_not_a_change(repo: Path) -> None:
    """작업 브랜치 끝을 승인했고 main 이 아직 그 앞이면, 승인 뒤로 병합된 것이 없다."""
    _git(repo, "checkout", "-qb", "feature-12")
    approved = _commit(repo, {MODELS: "# 새 모델\n"})
    assert GitWorkspace(repo).changed_since(approved) == ()


def test_missing_commit_or_main_is_unavailable(repo: Path) -> None:
    git = GitWorkspace(repo)
    with pytest.raises(HistoryUnavailable, match="승인한 커밋"):
        git.changed_since("0" * 40)
    approved = _git(repo, "rev-parse", "HEAD")
    _git(repo, "branch", "-m", "main", "trunk")
    with pytest.raises(HistoryUnavailable, match="main"):
        git.changed_since(approved)


def test_changed_since_uses_origin_main_when_remote(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    run_in(["git", "init", "-q", "--bare", str(origin)], tmp_path)
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    approved = _git(repo, "rev-parse", "HEAD")
    _commit(repo, {MODELS: "# 바뀐 모델\n"})
    git = GitWorkspace(repo)
    assert git.changed_since(approved) == ()  # GitHub 에 아직 병합되지 않았다
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "update-ref", "refs/remotes/origin/main", approved)
    assert git.changed_since(approved) == (MODELS,)  # 받아 와서 견준다


# ---------------------------------------------------------------- 명령 (실제 git·SQLite)


@pytest.fixture
def db(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "state" / "factory.db"
    monkeypatch.setenv("SF_DB", str(path))
    monkeypatch.chdir(repo)
    return path


@pytest.fixture
def world(repo: Path, db: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """에이전트·관문은 가짜, 승인 비교만 실제 git."""
    made = _world(db.parent, gate=[True], workspace=FakeWorkspace(remote=False))
    made.history = GitWorkspace(repo)
    _approval(made.conn, "a1", _git(repo, "rev-parse", "HEAD"))
    monkeypatch.setattr(cli, "make_run_adapters", lambda project, config: made)
    return made


Capture = pytest.CaptureFixture[str]


def test_cli_run_blocks_fe_and_names_files(repo: Path, world: World, capsys: Capture) -> None:
    _commit(repo, {MODELS: "# 바뀐 모델\n", VIEWS: "# 바뀐 뷰\n"})
    assert cli.main(["run", "13"]) == 3
    out = capsys.readouterr().out
    assert "[주의] backend 승인이 무효가 되었습니다" in out
    assert MODELS in out and VIEWS not in out
    assert out.splitlines()[-1] == f"다음: {REAPPROVE}"
    assert world.rows("SELECT count(*) FROM attempt") == [(0,)]
    assert _invalidated(world.conn)["a1"] is not None


def test_cli_run_fe_continues_after_screen_changes(
    repo: Path, world: World, capsys: Capture
) -> None:
    _commit(repo, {VIEWS: "# 바뀐 뷰\n", "frontend/templates/a.html": "<p>\n"})
    assert cli.main(["run", "13"]) == 0
    assert "무효" not in capsys.readouterr().out
    assert _invalidated(world.conn) == {"a1": None}


def test_cli_run_without_number_goes_idle_with_reapproval(
    repo: Path, world: World, capsys: Capture
) -> None:
    """끊긴 화면 이슈도 잇지 않고, 다음 할 일로 다시 승인을 안내한다."""
    world.conn.execute("UPDATE issue SET state='review' WHERE id='i1'")
    world.conn.execute("UPDATE issue SET state='in_progress' WHERE id='i3'")
    _commit(repo, {MODELS: "# 바뀐 모델\n"})
    assert cli.main(["run", "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["next"] == REAPPROVE
    assert body["data"]["blocked_fe"] == 1
    assert body["data"]["backend_invalidated"]["files"] == [MODELS]


def test_cli_run_with_missing_commit_blocks_and_tells_why(world: World, capsys: Capture) -> None:
    _approval(world.conn, "a2", "0" * 40)
    assert cli.main(["run", "13"]) == 3
    out = capsys.readouterr().out
    assert "승인한 커밋 000000000000 을 git 에서 찾을 수 없습니다" in out
    assert _invalidated(world.conn)["a2"] is not None


def test_cli_run_shows_first_files_and_keeps_all_in_data(
    repo: Path, world: World, capsys: Capture
) -> None:
    _commit(repo, {f"backend/apps/records/m{n}.py": "x\n" for n in range(7)})
    assert cli.main(["run", "13"]) == 3
    out = capsys.readouterr().out
    assert "파일 7개" in out and "외 2개" in out
    assert "m4.py" in out and "m5.py" not in out
    saved = sorted((repo / ".sf" / "runs").glob("*/run.json"))[-1]
    data = json.loads(saved.read_text(encoding="utf-8"))["data"]
    assert len(data["backend_invalidated"]["files"]) == 7


@pytest.fixture
def merged_issue(repo: Path, db: Path) -> Callable[[dict[str, str]], Path]:
    """승인 뒤 feature-11 을 만들어 main 에 병합한 프로젝트."""

    def make(files: dict[str, str]) -> Path:
        conn = open_store(db)
        _seed(conn)
        _approval(conn, "a1", _git(repo, "rev-parse", "HEAD"))
        conn.execute("UPDATE issue SET state='review', branch='feature-11' WHERE id='i1'")
        conn.close()
        _git(repo, "checkout", "-qb", "feature-11")
        _commit(repo, files)
        _git(repo, "checkout", "-q", "main")
        return db

    return make


def _row(db: Path) -> tuple[Any, ...]:
    conn = open_store(db)
    try:
        sql = "SELECT (SELECT state FROM issue WHERE id='i1'), invalidated_at FROM approval"
        return tuple(conn.execute(sql).fetchone())
    finally:
        conn.close()


def test_cli_sync_invalidates_after_merge(
    repo: Path, merged_issue: Callable[[dict[str, str]], Path], capsys: Capture
) -> None:
    db = merged_issue({MODELS: "# 바뀐 모델\n"})
    assert cli.main(["sync"]) == 0
    assert "무효" not in capsys.readouterr().out
    assert _row(db) == ("review", None)  # 병합 전에는 그대로
    _git(repo, "merge", "-q", "--no-ff", "-m", "병합", "feature-11")
    assert cli.main(["sync"]) == 0
    out = capsys.readouterr().out
    assert "병합 반영 — 완료 T-01" in out
    assert "[주의] backend 승인이 무효가 되었습니다" in out and MODELS in out
    assert out.splitlines()[-1] == f"다음: {REAPPROVE}"
    state, invalidated = _row(db)
    assert state == "done" and invalidated is not None


def test_cli_sync_keeps_approval_after_screen_merge(
    repo: Path, merged_issue: Callable[[dict[str, str]], Path], capsys: Capture
) -> None:
    db = merged_issue({VIEWS: "# 바뀐 뷰\n"})
    _git(repo, "merge", "-q", "--no-ff", "-m", "병합", "feature-11")
    assert cli.main(["sync"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "다음: sf status"
    assert _row(db) == ("done", None)


def test_cli_status_does_not_change_db(repo: Path, world: World, capsys: Capture) -> None:
    """sf status 는 읽기만 한다. 무효가 될 변경이 있어도 DB 를 바꾸지 않는다."""
    _commit(repo, {MODELS: "# 바뀐 모델\n"})
    before = list(world.conn.iterdump())
    for args in (["status"], ["status", "13"], ["status", "--time"]):
        assert cli.main(args) == 0
    assert list(world.conn.iterdump()) == before
    assert _invalidated(world.conn) == {"a1": None}
