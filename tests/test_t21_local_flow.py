"""T-21 v0.1 마감 시험에서 드러난 빈틈: 원격 없는 프로젝트의 검토와, 병합 → 완료.

관련: T-21, T-13, T-14, AC-05.5, AC-06.4, BR-12, 도메인정의서 §4.1(검토 대기 → 완료: 사람이 병합).
값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import pytest

import sf.cli as cli
from sf.adapters.git import GitWorkspace
from sf.adapters.process import run_in
from sf.adapters.store import SqliteIssueRepository, open_store
from sf.production.services import mark_merged, run_issue
from tests.test_t14_run import FakeWorkspace, _clock, _request, _world

GIT_USER = ["-c", "user.email=sf@example.invalid", "-c", "user.name=sf"]


# ---------------------------------------------------------------- sf run: PR 없이 검토 대기


def test_run_without_remote_leaves_branch_for_review(tmp_path: Path) -> None:
    """원격이 없으면 push·PR 없이 브랜치를 검토 대기로 둔다 (BR-12: 병합은 사람)."""
    world = _world(tmp_path, gate=[True], workspace=FakeWorkspace(remote=False))
    outcome = run_issue(world.ports(), _request(tmp_path, number=11), _clock)
    assert (outcome.verdict, outcome.pr_number, outcome.branch) == ("pass", None, "feature-11")
    assert world.pulls.opened == []
    assert not any(e.startswith("push") for e in world.workspace.events)
    assert world.rows("SELECT state, branch, pr_number FROM issue WHERE id='i1'") == [
        ("review", "feature-11", None)
    ]


# ---------------------------------------------------------------- 병합 판단 (실제 git)


def _git(root: Path, *args: str) -> str:
    return run_in(["git", *GIT_USER, *args], root).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("a\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "처음")
    _git(root, "checkout", "-qb", "feature-11")
    (root / "b.txt").write_text("b\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "작업")
    _git(root, "checkout", "-q", "main")
    return root


def test_merged_follows_main_locally(repo: Path) -> None:
    git = GitWorkspace(repo)
    assert not git.has_remote()
    assert not git.merged("feature-11")
    assert not git.merged("없는-브랜치")
    _git(repo, "merge", "-q", "--no-ff", "-m", "병합", "feature-11")
    assert git.merged("feature-11")


def test_merged_uses_origin_main_when_remote(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    run_in(["git", "init", "-q", "--bare", str(origin)], tmp_path)
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main", "feature-11")
    git = GitWorkspace(repo)
    assert git.has_remote() and not git.merged("feature-11")
    _git(repo, "merge", "-q", "--no-ff", "-m", "병합", "feature-11")
    assert not git.merged("feature-11")  # 로컬 병합만으로는 아님: GitHub(origin) 기준
    _git(repo, "push", "-q", "origin", "main")
    assert git.merged("feature-11")


# ---------------------------------------------------------------- 병합 → 완료 → 후행 이슈 준비


def _seed_review(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES ('p', 't', 'pk', '/x')"
    )
    for issue_id, key, state, branch in (
        ("i1", "T-01", "review", "feature-T-01"),
        ("i2", "T-02", "review", "feature-T-02"),
        ("i3", "T-03", "waiting", None),
    ):
        conn.execute(
            "INSERT INTO issue (id, created_at, package_id, task_key, title, area, state, branch)"
            " VALUES (?, 't', 'p', ?, '제목', 'be', ?, ?)",
            (issue_id, key, state, branch),
        )


def test_mark_merged_only_touches_merged_review_issues(tmp_path: Path) -> None:
    conn = open_store(tmp_path / "f.db")
    _seed_review(conn)
    repo = SqliteIssueRepository(conn)
    assert mark_merged(repo, "pk", lambda b: b == "feature-T-01") == ["T-01"]
    states = conn.execute("SELECT task_key, state FROM issue ORDER BY task_key").fetchall()
    assert states == [("T-01", "done"), ("T-02", "review"), ("T-03", "waiting")]
    assert mark_merged(repo, "pk", lambda b: b == "feature-T-01") == []  # 다시 돌려도 같다
    assert mark_merged(repo, "없음", lambda b: True) == []


def test_cli_sync_local_project_marks_merged_done(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """원격 없는 프로젝트: sf sync 는 GitHub 없이 병합된 브랜치만 완료로 바꾼다 (종료 0)."""
    db = tmp_path / "state" / "f.db"
    monkeypatch.setenv("SF_DB", str(db))
    (repo / "sf.toml").write_text('[project]\nname = "pk"\n', encoding="utf-8")
    monkeypatch.chdir(repo)
    db.parent.mkdir()
    conn = open_store(db)
    _seed_review(conn)
    conn.execute("UPDATE issue SET branch='feature-11' WHERE id='i1'")
    conn.commit()
    conn.close()

    def no_tracker() -> None:
        raise AssertionError("원격이 없으면 GitHub 를 부르지 않는다")

    monkeypatch.setattr(cli, "make_issue_tracker", no_tracker)
    _git(repo, "merge", "-q", "--no-ff", "-m", "병합", "feature-11")
    assert cli.main(["sync"]) == 0
    out = capsys.readouterr().out
    assert "[통과] 병합 반영 — 완료 T-01" in out
    assert "로컬 프로젝트 — GitHub 단계 없음" in out


def test_run_in_gives_children_empty_stdin(tmp_path: Path) -> None:
    """하위 프로세스는 표준 입력을 물려받지 않는다 (OpenCode 가 fd 0 오류로 죽던 일)."""
    import sys

    code = "import sys; print(repr(sys.stdin.read()))"
    assert run_in([sys.executable, "-c", code], tmp_path).stdout.strip() == "''"


def test_issue_ref_accepts_number_or_task_key() -> None:
    """원격 없는 프로젝트의 이슈는 GitHub 번호가 없어 작업 번호로 고른다 (sf run T-01)."""
    assert (cli.issue_ref("12"), cli.issue_ref("T-01")) == (12, "T-01")
    with pytest.raises(argparse.ArgumentTypeError):
        cli.issue_ref("abc")


def test_run_by_task_key_reruns_needs_human_issue(tmp_path: Path) -> None:
    world = _world(tmp_path, gate=[True], workspace=FakeWorkspace(remote=False))
    world.conn.execute("UPDATE issue SET state='needs_human', github_number=NULL WHERE id='i1'")
    outcome = run_issue(world.ports(), _request(tmp_path, number="T-01"), _clock)
    assert outcome.issue is not None and outcome.issue.task_key == "T-01"
    assert outcome.verdict == "pass"


# ---------------------------------------------------------------- 검사 12: 이슈 관문 범위와 _HASH


def test_issue_gate_doc_sync_skips_not_yet_built_items() -> None:
    """첫 이슈(T-01 모델)는 API 가 없어 차이 0 이 안 된다 → 이슈 관문은 아직 없는 것만 넘긴다."""
    import json

    from sf.gate.domain import SchemaEntry
    from sf.gate.services import check_doc_sync
    from tests.test_t18_doc_sync import TABLE_SQL, FakeBackend, _api, _model

    documented = _api({"/api/records/": ["get"], "/api/items/": ["post"]}, {"Record": ["id"]})
    built = _api({"/api/records/": ["get"]}, {"Record": ["id", "extra"]})
    later = "CREATE TABLE records_later (id char(32) NOT NULL PRIMARY KEY)"
    docs = {
        "7-swagger.json": json.dumps(documented),
        "schema.sql": f"{TABLE_SQL};\n{later};\n",
        "6-erd.md": "`records_record` `records_later`",
    }
    entries = [SchemaEntry("table", "records_record", TABLE_SQL)]
    backend = FakeBackend(built, entries, [_model("records", "Record", "ENT-02 기록.")])
    full = {(f.target, f.problem) for f in check_doc_sync(backend, docs, {"ENT-02"}).findings}
    part = check_doc_sync(backend, docs, {"ENT-02"}, partial=True).findings
    assert ("POST /api/items/", "구현에 없는 엔드포인트") in full
    assert ("table records_later", "마이그레이션 결과에 없음") in full
    assert [(f.target, f.problem) for f in part] == [("schema Record.extra", "스키마 속성이 다름")]


def test_schema_hash_placeholder_matches_django_index_name() -> None:
    """schema.sql 의 인덱스 이름 _HASH 는 Django 가 붙인 8자리 해시와 같다고 본다 (시범 확인 8)."""
    from sf.gate.domain import SchemaEntry, compare_schema

    doc = [SchemaEntry("index", "loan_x_HASH", 'CREATE INDEX "loan_x_HASH" ON "loan" ("x")')]
    act = [
        SchemaEntry("index", "loan_x_9e326ce7", 'CREATE INDEX "loan_x_9e326ce7" ON "loan" ("x")')
    ]
    assert compare_schema(doc, act) == []
    other = [
        SchemaEntry("index", "loan_y_9e326ce7", 'CREATE INDEX "loan_y_9e326ce7" ON "loan" ("y")')
    ]
    assert {f.problem for f in compare_schema(doc, other)} == {
        "schema.sql 에 없음",
        "마이그레이션 결과에 없음",
    }


def test_trace_skips_empty_test_package_files() -> None:
    """빈 tests/__init__.py 는 관련 ID 를 적을 곳이 없다 → 검사 11 에서 뺀다 (T-21 시범)."""
    from sf.gate.scans import trace_findings

    changed = {
        "backend/apps/loans/tests/__init__.py": "",
        "backend/apps/loans/tests/unit/test_a.py": '"""T-01 모델."""\n',
    }
    assert trace_findings(changed, ["T-01"]) == []
    only_empty = {"backend/apps/loans/tests/__init__.py": "\n"}
    assert [f.message for f in trace_findings(only_empty, ["T-01"])] == [
        "이 이슈에서 바뀐 테스트가 없음"
    ]


def test_plan_budget_leaves_room_after_reasoning() -> None:
    """생각하는 모델은 2048 토큰을 생각에 다 써서 plan.md 가 비었다 (T-21 시범)."""
    from sf.production.services import PLAN_MAX_TOKENS

    assert PLAN_MAX_TOKENS >= 8192


def test_fix_issue_from_failed_approval_can_be_selected() -> None:
    """AC-09.6: backend 확인 실패로 만든 수정 이슈의 번호도 sf run·status 가 받는다."""
    assert cli.issue_ref("B20261220011028-03") == "B20261220011028-03"
    for text in ("B-03", "B20261220011028", "X-01"):
        with pytest.raises(argparse.ArgumentTypeError):
            cli.issue_ref(text)
