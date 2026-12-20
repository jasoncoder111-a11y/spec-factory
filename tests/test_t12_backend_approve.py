"""T-12 남은 조건·T-19: backend 승인과 수동 확인 목록 (sf approve backend).

관련: T-12, T-19, F-09, WF-F07, AC-09.1·09.2·09.6·09.7, BR-14, BR-15, BR-16.
값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import io
import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.process import run_in
from sf.adapters.store import (
    SqliteApprovalRepository,
    SqliteGateRepository,
    SqliteIssueRepository,
    SqliteRunRepository,
    open_store,
)
from sf.approval.domain import (
    BACKEND_CHECKLIST,
    CheckAnswer,
    ReasonRequired,
    backend_checklist,
)
from sf.approval.services import BackendApproval, approve_backend
from sf.gate.backend import BACKEND_CHECKS, BackendChecks, GateCheck
from sf.production.domain import PlanNotApproved, PlanTask
from sf.production.ports import TrackerUnavailable
from sf.production.services import open_followup_issue

PKG = "edu-record"
NOW = datetime(2027, 1, 20, 6, 12, 30, tzinfo=UTC)
NOTES = [
    {"area": "보안", "location": None, "text": "수식 셀 처리 테스트 없음"},
    {"area": "SOLID", "location": "backend/apps/records/services.py:42",
     "text": "RecordService 가 파일 경로를 직접 엶"},
]  # fmt: skip


def _seed_package(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES ('p1', ?, ?, '/w')",
        (NOW.isoformat(), PKG),
    )


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_store(tmp_path / "factory.db")
    _seed_package(connection)
    yield connection
    connection.close()


class FakeTracker:
    def __init__(self, down: bool = False) -> None:
        self.down = down
        self.created: list[tuple[str, str, list[str]]] = []

    def create_issue(self, title: str, body: str, labels: list[str]) -> int:
        if self.down:
            raise TrackerUnavailable("gh 인증 없음")
        self.created.append((title, body, labels))
        return 40 + len(self.created)

    def issue_state(self, number: int) -> str:
        return "open"

    def close_issue(self, number: int) -> None:
        return None


# ---------------------------------------------------------------- 도메인


def test_skipped_item_needs_comment() -> None:
    """BR-16, AC-09.6: 건너뜀은 의견이 필수."""
    with pytest.raises(ReasonRequired):
        CheckAnswer.of(1, "항목", "skipped", "  ")
    assert CheckAnswer.of(1, "항목", "skipped", " 샘플 없음 ").comment == "샘플 없음"
    assert CheckAnswer.of(2, "항목", "pass", "").comment is None
    with pytest.raises(ValueError, match="알 수 없는 답"):
        CheckAnswer.of(3, "항목", "maybe", "")


def test_checklist_appends_review_notes_once() -> None:
    """AC-09.7: 검토 의견은 고정 항목 뒤에 항목으로 붙는다."""
    items = backend_checklist(["[검토 의견·보안] a", "[검토 의견·보안] a", " "])
    assert items == (*BACKEND_CHECKLIST, "[검토 의견·보안] a")
    assert len(BACKEND_CHECKLIST) == 10


# ---------------------------------------------------------------- 유스케이스 (실제 SQLite)


def _answers() -> list[CheckAnswer]:
    return [
        CheckAnswer.of(1, "Swagger 호출", "pass", ""),
        CheckAnswer.of(2, "엑셀 가져오기", "skipped", "현업 샘플을 아직 못 받음"),
        CheckAnswer.of(3, "수식 셀 처리 테스트 없음", "fail", "TC 추가 필요"),
    ]


def _approve(conn: sqlite3.Connection, tree: str, decision: Any = "approved",
             comment: str | None = None) -> Any:  # fmt: skip
    opened: list[int] = []

    def open_issue(answer: CheckAnswer, moment: str) -> tuple[str, str]:
        opened.append(answer.item_no)
        task = PlanTask(f"B-{answer.item_no}", "확인 실패", "be", "중", (), (), (), False)
        return open_followup_issue(SqliteIssueRepository(conn), FakeTracker(), PKG, task)

    request = BackendApproval("c" * 40, tree, "이품질", decision, comment, _answers())
    return approve_backend(SqliteApprovalRepository(conn), request, open_issue, lambda: NOW)


def test_backend_approval_records_items_and_failed_issue(conn: sqlite3.Connection) -> None:
    """AC-09.1·09.6: 승인(대상 커밋·트리 해시)과 항목별 답, 실패 항목은 새 이슈에 잇는다."""
    result = _approve(conn, "tree-1")
    assert result.issues == {3: "#41"}
    row = conn.execute(
        "SELECT stage, target_kind, target_ref, target_hash, approver, decision FROM approval"
    ).fetchone()
    assert row == ("backend", "commit", "c" * 40, "tree-1", "이품질", "approved")
    items = conn.execute(
        "SELECT i.item_no, i.result, i.comment, s.task_key, s.github_number, s.state "
        "FROM approval_check_item i LEFT JOIN issue s ON s.id = i.created_issue_id "
        "ORDER BY i.item_no"
    ).fetchall()
    assert items == [
        (1, "pass", None, None, None, None),
        (2, "skipped", "현업 샘플을 아직 못 받음", None, None, None),
        (3, "fail", "TC 추가 필요", "B-3", 41, "ready"),
    ]
    assert SqliteRunRepository(conn).backend_approved()


def test_backend_change_invalidates_previous_approval(conn: sqlite3.Connection) -> None:
    """BR-14, AC-09.3: backend 트리가 바뀌면 이전 backend 승인이 무효."""
    first = _approve(conn, "tree-1")
    conn.execute("DELETE FROM approval_check_item")
    conn.execute("DELETE FROM issue")
    second = _approve(conn, "tree-2", "rejected", "수식 셀 테스트 추가 후 재승인")
    assert (first.invalidated, second.invalidated) == (0, 1)
    rows = conn.execute(
        "SELECT target_hash, decision, invalidated_at IS NOT NULL FROM approval ORDER BY rowid"
    ).fetchall()
    assert rows == [("tree-1", "approved", 1), ("tree-2", "rejected", 0)]
    assert not SqliteRunRepository(conn).backend_approved()


def test_reject_without_reason_writes_nothing(conn: sqlite3.Connection) -> None:
    with pytest.raises(ReasonRequired):
        _approve(conn, "tree-1", "rejected", " ")
    assert conn.execute("SELECT count(*) FROM approval").fetchone() == (0,)


def test_followup_issue_without_tracker_or_package(conn: sqlite3.Connection) -> None:
    task = PlanTask("B-9", "확인 실패", "be", "중", (), (), ("조건",), False)
    repo = SqliteIssueRepository(conn)
    assert open_followup_issue(repo, FakeTracker(down=True), PKG, task)[1] == "B-9"
    other = PlanTask("B-10", "확인 실패", "be", "중", (), (), (), False)
    assert open_followup_issue(repo, None, PKG, other)[1] == "B-10"
    with pytest.raises(PlanNotApproved):
        open_followup_issue(repo, None, "없는-프로젝트", task)


# ---------------------------------------------------------------- 명령 (실제 git)


def _checks() -> BackendChecks:
    return BackendChecks(tuple(GateCheck(n, "검사", "t", "1", "pass", None, "/o") for n in
                               BACKEND_CHECKS))  # fmt: skip


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db = tmp_path / "state" / "factory.db"
    monkeypatch.setenv("SF_DB", str(db))
    monkeypatch.setenv("SF_APPROVER", "이품질")
    root = tmp_path / "work" / PKG
    (root / "backend").mkdir(parents=True)
    (root / "backend" / "manage.py").write_text("# 백엔드\n", encoding="utf-8")
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.email=sf@example.invalid", "-c", "user.name=sf", "commit", "-qm", "x"],
    ):
        run_in(["git", *args], root)  # fmt: skip
    commit = run_in(["git", "rev-parse", "HEAD"], root).stdout.strip()
    monkeypatch.chdir(root)
    db.parent.mkdir(parents=True)
    conn = open_store(db)
    _seed_package(conn)
    conn.commit()
    conn.close()
    answers: list[str] = []
    tracker = FakeTracker()
    monkeypatch.setattr(cli, "ask_user", lambda prompt: answers.pop(0))
    monkeypatch.setattr(cli, "make_issue_tracker", lambda: tracker)
    return {"db": db, "root": root, "commit": commit, "answers": answers, "tracker": tracker}


def _pass_gate(world: dict[str, Any], run_key: str = "RUN-20270120-2") -> None:
    conn = open_store(world["db"])
    repo = SqliteGateRepository(conn)
    run_id = repo.start_gate_run(run_key, "mac", world["commit"], NOW.isoformat())
    repo.add_backend_gate(run_id, world["commit"], _checks(), NOW.isoformat())
    conn.commit()
    conn.close()
    out = world["root"] / ".sf" / "runs" / run_key / "backend"
    out.mkdir(parents=True)
    data = {"commit": world["commit"], "model": "gpt-oss-20b", "notes": NOTES}
    (out / "review.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_cli_approve_backend_needs_passed_gate(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """BR-16: 이 커밋의 마감 관문 통과가 없으면 목록을 띄우지 않는다 (종료 3)."""
    assert cli.main(["approve", "backend"]) == 3
    out = capsys.readouterr().out
    assert "마감 관문 통과 기록이 없습니다" in out
    assert out.splitlines()[-1] == "다음: sf gate backend"


def test_cli_approve_backend_with_review_items(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """WF-F07: 고정 10개 + 검토 의견 2개, 건너뜀 의견 다시 묻기, 실패 항목 새 이슈, 반려."""
    _pass_gate(world)
    answers = world["answers"]
    answers += ["1"] * 9 + ["3", "", "사람 커밋 없음"]  # 10번: 건너뜀, 빈 의견은 다시 묻는다
    answers += ["2", "TC 추가 필요", "2", "경로 주입으로 변경"]  # 검토 의견 2개 실패
    answers += ["반려", "수식 셀 테스트 추가·파일 경로 주입 후 재승인"]
    assert cli.main(["approve", "backend"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0].startswith("sf approve backend · edu-record · RUN-")
    assert lines[1] == f"대상 커밋 {world['commit'][:12]} · 승인자 이품질"
    assert (
        lines[2]
        == "자동 검사: 마감 관문 [통과] (RUN-20270120-2) · 검수 모델 의견 2건 (보안 1, SOLID 1)"
    )
    assert " 10. 건너뜀  사람 커밋 없음" in out
    assert " 11. 실패  TC 추가 필요  → 새 이슈 #41" in out
    assert " 12. 실패  경로 주입으로 변경  → 새 이슈 #42" in out
    assert "[기록] 반려 · 실패 항목 11·12 은 새 이슈로 만들었습니다" in out
    assert lines[-1] == "다음: 고친 뒤 sf gate backend 후 sf approve backend"
    title = world["tracker"].created[0][0]
    assert title.startswith("[BE] B20") and "backend 확인 실패: [검토 의견·보안]" in title
    conn = open_store(world["db"])
    texts = [
        r[0] for r in conn.execute("SELECT item_text FROM approval_check_item ORDER BY item_no")
    ]
    conn.close()
    assert texts[11].startswith("[검토 의견·SOLID] backend/apps/records/services.py:42: ")
    assert texts[11].endswith("RecordService 가 파일 경로를 직접 엶")


def test_cli_approve_backend_approve_json(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    _pass_gate(world)
    world["answers"] += ["통과"] * 12 + ["승인"]
    assert cli.main(["approve", "backend", "--json", "--comment", "확인 완료"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["command"] == "approve backend"
    assert data["data"]["decision"] == "approved" and data["data"]["comment"] == "확인 완료"
    assert len(data["data"]["items"]) == 12
    assert data["next"] == "sf run (화면 이슈)"


def test_cli_approve_backend_input_ends_early_exits_three(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-21: 답하는 도중 입력이 끝나면(EOF) 종료 3, 승인 기록도 새 이슈도 없다."""
    _pass_gate(world)
    monkeypatch.setattr(cli, "ask_user", input)
    monkeypatch.setattr("sys.stdin", io.StringIO("1\n2\n의견\n"))
    assert cli.main(["approve", "backend"]) == 3
    out = capsys.readouterr().out
    assert "입력이 끝나" in out
    assert out.splitlines()[-1] == "다음: 답을 끝까지 넣어 다시 sf approve backend"
    assert world["tracker"].created == []
    conn = open_store(world["db"])
    try:
        assert conn.execute("SELECT COUNT(*) FROM approval").fetchone()[0] == 0
    finally:
        conn.close()


def test_cli_approve_backend_outside_git(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    import shutil

    shutil.rmtree(world["root"] / ".git")
    assert cli.main(["approve", "backend"]) == 3
    assert "git 저장소가 아닙니다" in capsys.readouterr().out


def test_cli_review_notes_of_other_commit_are_ignored(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """다른 커밋에서 받은 검토 의견은 확인 목록에 넣지 않는다."""
    _pass_gate(world)
    review = world["root"] / ".sf" / "runs" / "RUN-20270120-2" / "backend" / "review.json"
    review.write_text(json.dumps({"commit": "0" * 40, "notes": NOTES}), encoding="utf-8")
    world["answers"] += ["1"] * 10 + ["승인"]
    assert cli.main(["approve", "backend"]) == 0
    assert "검수 모델 의견 0건" in capsys.readouterr().out


def test_cli_approve_backend_shows_partial_review(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """일부만 검토한 관문이면 첫 질문에서(답하기 전에) 못 본 파일을 알리고 결과에도 남긴다."""
    _pass_gate(world)
    review = world["root"] / ".sf" / "runs" / "RUN-20270120-2" / "backend" / "review.json"
    data = json.loads(review.read_text(encoding="utf-8"))
    data["skipped"] = [{"path": "backend/apps/records/views.py", "reason": "빈 답"}]
    review.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    answers, prompts = ["1"] * 12 + ["승인", ""], []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return answers.pop(0)

    monkeypatch.setattr(cli, "ask_user", ask)
    assert cli.main(["approve", "backend"]) == 0
    notice = (
        "검토 모델이 일부만 검토했습니다. 검토하지 않은 파일 1개: backend/apps/records/views.py"
    )
    assert notice in prompts[0] and not any(notice in p for p in prompts[1:])
    assert f"[주의] {notice}" in capsys.readouterr().out


def test_cli_failed_item_without_package_row(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    _pass_gate(world)
    conn = open_store(world["db"])
    conn.execute("DELETE FROM spec_package")
    conn.commit()
    conn.close()
    world["answers"] += ["2", "안 됨"] + ["1"] * 11 + ["승인"]
    assert cli.main(["approve", "backend"]) == 3
    assert "공장 DB 에 이 프로젝트가 없습니다" in capsys.readouterr().out


def test_cli_reject_without_reason(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    _pass_gate(world)
    world["answers"] += ["1"] * 12 + ["반려", " "]
    assert cli.main(["approve", "backend"]) == 3
    assert "BR-15" in capsys.readouterr().out
