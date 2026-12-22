"""T-24 최종 승인 테스트 (sf approve final): 선행 조건, 확인 목록, 기록, 명령.

관련: T-24, F-09, WF-F07(§6.1), AC-09.1·09.2·09.3·09.6, BR-14, BR-15, BR-16, 7-cli-spec §5.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 설계: sf-pilot/t24-design.md.

구현이 맞춰야 할 인터페이스
===========================

순수 규칙 `sf/approval/domain.py`
    STAGE_FINAL = "final"
    FINAL_CHECKLIST: tuple[str, ...]   # 고정 6개 (설계 §2). 항목 1 에 "SC-04.7", 5 에 "human"
    @dataclass(frozen=True) Shortfall:
        code: str      # "backend_missing" | "backend_invalid" | "e2e_missing" | "e2e_failed"
                       # | "uncommitted"
        message: str   # backend_missing 은 "backend 승인" 과 "없", backend_invalid 는 "무효",
                       # e2e_* 는 "E2E" (failed 는 "실패" 도), uncommitted 는 "커밋하지 않은 변경"
        next_step: str # backend_* 는 "sf approve backend" 를, e2e_* 는 "sf gate e2e" 를 포함,
                       # uncommitted 는 "커밋" 을 포함
    backend_approval_state(records: Iterable[ApprovalRecord]) -> Literal["valid","invalid","none"]
        records 는 approval 한 행들(stage 가 섞여 있어도 됨). stage='backend' 만 본다.
        invalidated_at 이 없는 마지막 backend 결정이 approved 면 "valid".
        그렇지 않고 승인된 backend 기록이 하나라도 있으면(전부 무효, 또는 마지막 유효가
        반려) "invalid". backend 기록이 없거나 반려뿐이면 "none".
    final_shortfalls(backend: str, e2e: str, uncommitted: bool) -> tuple[Shortfall, ...]
        backend = backend_approval_state 의 값. e2e = HEAD 의 마지막 E2E 관문:
        "pass" | "fail" | "none". 모자란 것을 backend, e2e, uncommitted 순서로 모두 돌려준다.
        다 갖췄으면 빈 튜플.

서비스 `sf/approval/services.py`
    @dataclass(frozen=True) FinalApproval(commit, approver, decision, comment, answers)
    approve_final(repo, request, open_issue, clock=...) -> 결과 (.approval_id, .issues)
        approval(stage='final', target_kind='commit', target_ref=target_hash=commit) 하나와
        approval_check_item 을 남긴다(backend 의 approve_backend 와 같은 꼴, open_issue 도 같음).
        반려 사유가 없으면 ReasonRequired 이고 아무것도 쓰지 않는다. backend 승인은 건드리지 않는다.

저장소 `sf/adapters/store.py`
    SqliteGateRepository.latest_e2e_gate(commit_sha) -> tuple[str, str] | None
        그 커밋의 가장 최근 gate='e2e' 관문 (판정, run_key). 없으면 None.

명령 `sf/cli/approve_final.py`, `sf/cli/__init__.py`
    run_approve_final(report, project, conn, options, make_tracker) / render_approve_final(report)
    `sf approve final` (stage choices 에 'final'), 명령 이름 "approve final".
    순서: 커밋 안 된 변경(.sf/ 제외)·backend 승인(check_backend_approval 로 무효 확인 뒤)·
    HEAD 의 E2E 를 확인 -> 모자라면 입력 함수를 부르지 않고 종료 3, 부족한 것을 모두 항목으로 보이고
    마지막 줄 "다음: ..." 에 해당 다음 할 일. 다 갖추면 확인 6개를 묻는다.
    --json data: target(HEAD), approver, backend{commit}, e2e{run_key, commit}, decision, comment,
    items[{item_no, text, result, comment, issue}].
    다음 할 일: 승인 "sf build-kit", 반려 실패 이슈 번호들과 "sf run" 과 "sf gate e2e".
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.process import run_in
from sf.adapters.store import (
    SqliteApprovalRepository,
    SqliteGateRepository,
    SqliteIssueRepository,
    open_store,
)
from sf.approval.domain import (
    FINAL_CHECKLIST,
    STAGE_FINAL,
    CheckAnswer,
    ReasonRequired,
    Shortfall,
    backend_approval_state,
    final_shortfalls,
)
from sf.approval.ports import ApprovalRecord, NewApproval
from sf.approval.services import FinalApproval, approve_final
from sf.gate.backend import GateCheck
from sf.production.domain import PlanTask
from sf.production.services import open_followup_issue

PKG = "edu-record"
NOW = datetime(2027, 2, 10, 5, 30, tzinfo=UTC)
SHA = "c" * 40


# ---------------------------------------------------------------- 순수 규칙


def test_final_checklist_has_six_fixed_items() -> None:
    """T-24, AC-09.1, WF-F07: 고정 확인 항목 6개."""
    assert len(FINAL_CHECKLIST) == 6 and len(set(FINAL_CHECKLIST)) == 6
    assert "SC-04.7" in FINAL_CHECKLIST[0]
    assert "human" in FINAL_CHECKLIST[4]
    assert STAGE_FINAL == "final"


def _record(
    decision: str, invalidated: str | None = None, stage: str = "backend"
) -> ApprovalRecord:
    return ApprovalRecord("a", stage, "commit", SHA, "t", decision, invalidated)


def test_backend_state_valid_invalid_none() -> None:
    """T-24, BR-14: 유효한 마지막 backend 결정이 승인이면 valid, 무효뿐이면 invalid."""
    assert backend_approval_state([]) == "none"
    assert backend_approval_state([_record("approved", stage="final")]) == "none"
    assert backend_approval_state([_record("rejected")]) == "none"
    assert backend_approval_state([_record("approved")]) == "valid"
    assert backend_approval_state([_record("approved", "2027-02-01T00:00:00")]) == "invalid"
    both = [_record("approved", "2027-02-01T00:00:00"), _record("approved")]
    assert backend_approval_state(both) == "valid"
    assert backend_approval_state([_record("approved", "2027-02-01T00:00:00"),
                                   _record("rejected")]) == "invalid"  # fmt: skip


def test_final_shortfalls_all_met_is_empty() -> None:
    assert final_shortfalls("valid", "pass", False) == ()


def test_final_shortfalls_reports_each_missing_with_next_step() -> None:
    """T-24, BR-16: 모자란 것을 모두, backend·e2e·커밋 순서로 다음 할 일과 함께."""
    found = final_shortfalls("none", "none", True)
    assert [s.code for s in found] == ["backend_missing", "e2e_missing", "uncommitted"]
    assert all(isinstance(s, Shortfall) for s in found)
    assert "backend 승인" in found[0].message and "없" in found[0].message
    assert "sf approve backend" in found[0].next_step
    assert "E2E" in found[1].message and "sf gate e2e" in found[1].next_step
    assert "커밋하지 않은 변경" in found[2].message and "커밋" in found[2].next_step


def test_final_shortfalls_invalid_backend_and_failed_e2e() -> None:
    found = final_shortfalls("invalid", "fail", False)
    assert [s.code for s in found] == ["backend_invalid", "e2e_failed"]
    assert "무효" in found[0].message and "sf approve backend" in found[0].next_step
    assert "E2E" in found[1].message and "실패" in found[1].message
    assert "sf gate e2e" in found[1].next_step


# ---------------------------------------------------------------- 유스케이스·저장소 (실제 SQLite)


class FakeTracker:
    def __init__(self) -> None:
        self.created: list[tuple[str, str, list[str]]] = []

    def create_issue(self, title: str, body: str, labels: list[str]) -> int:
        self.created.append((title, body, labels))
        return 40 + len(self.created)

    def issue_state(self, number: int) -> str:
        return "open"

    def close_issue(self, number: int) -> None:
        return None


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


def _checks(verdict: str) -> list[GateCheck]:
    return [
        GateCheck(15, "외부 연결", "guard", "1", verdict, None, "/o"),  # type: ignore[arg-type]
        GateCheck(16, "E2E 시나리오", "pytest", "8", verdict, "SC 3개", "/o"),  # type: ignore[arg-type]
    ]


def _add_e2e(
    conn: sqlite3.Connection, commit: str, verdict: str, run_key: str, at: datetime
) -> None:
    repo = SqliteGateRepository(conn)
    run_id = repo.start_gate_run(run_key, "mac", commit, at.isoformat())
    repo.add_e2e_gate(run_id, commit, _checks(verdict), at.isoformat())
    conn.commit()


def test_latest_e2e_gate_picks_latest_for_commit(conn: sqlite3.Connection) -> None:
    """T-24: 그 커밋의 가장 최근 e2e 관문만 본다. 다른 커밋·다른 관문은 세지 않는다."""
    repo = SqliteGateRepository(conn)
    assert repo.latest_e2e_gate(SHA) is None
    _add_e2e(conn, SHA, "pass", "RUN-20270210-1", NOW)
    _add_e2e(conn, "d" * 40, "fail", "RUN-20270210-2", NOW + timedelta(minutes=1))
    assert repo.latest_e2e_gate(SHA) == ("pass", "RUN-20270210-1")
    _add_e2e(conn, SHA, "fail", "RUN-20270210-3", NOW + timedelta(minutes=2))
    assert repo.latest_e2e_gate(SHA) == ("fail", "RUN-20270210-3")
    assert repo.latest_e2e_gate("e" * 40) is None


def _answers() -> list[CheckAnswer]:
    texts = FINAL_CHECKLIST
    return [
        CheckAnswer.of(1, texts[0], "pass", ""),
        CheckAnswer.of(2, texts[1], "skipped", "스크린샷 폴더를 못 열었음"),
        CheckAnswer.of(3, texts[2], "fail", "빈 목록 문구가 다름"),
        CheckAnswer.of(4, texts[3], "pass", ""),
        CheckAnswer.of(5, texts[4], "pass", ""),
        CheckAnswer.of(6, texts[5], "pass", ""),
    ]


def _approve(conn: sqlite3.Connection, decision: Any = "approved",
             comment: str | None = None) -> Any:  # fmt: skip
    tracker = FakeTracker()

    def open_issue(answer: CheckAnswer, moment: str) -> tuple[str, str]:
        task = PlanTask(f"F-{answer.item_no}", "확인 실패", "fe", "중", (), (), (), False)
        return open_followup_issue(SqliteIssueRepository(conn), tracker, PKG, task)

    request = FinalApproval(SHA, "이품질", decision, comment, _answers())
    return approve_final(SqliteApprovalRepository(conn), request, open_issue, lambda: NOW)


def test_approve_final_records_commit_target_and_items(conn: sqlite3.Connection) -> None:
    """T-24, AC-09.1·09.6: 대상은 커밋 해시, 항목 6개, 실패 항목은 새 이슈에 잇는다."""
    result = _approve(conn)
    assert result.issues == {3: "#41"}
    row = conn.execute(
        "SELECT stage, target_kind, target_ref, target_hash, approver, decision FROM approval"
    ).fetchone()
    assert row == ("final", "commit", SHA, SHA, "이품질", "approved")
    items = conn.execute(
        "SELECT i.item_no, i.result, i.comment, s.github_number "
        "FROM approval_check_item i LEFT JOIN issue s ON s.id = i.created_issue_id "
        "ORDER BY i.item_no"
    ).fetchall()
    assert items == [
        (1, "pass", None, None),
        (2, "skipped", "스크린샷 폴더를 못 열었음", None),
        (3, "fail", "빈 목록 문구가 다름", 41),
        (4, "pass", None, None),
        (5, "pass", None, None),
        (6, "pass", None, None),
    ]


def test_approve_final_leaves_backend_approval_valid(conn: sqlite3.Connection) -> None:
    """T-24, BR-14: 최종 승인은 backend 승인을 무효로 하지 않는다."""
    repo = SqliteApprovalRepository(conn)
    repo.add_approval(NewApproval(NOW.isoformat(), "backend", "commit", "b" * 40, "tree",
                                  "이품질", "approved", None))  # fmt: skip
    conn.commit()
    _approve(conn)
    states = conn.execute(
        "SELECT stage, invalidated_at IS NULL FROM approval ORDER BY rowid"
    ).fetchall()
    assert states == [("backend", 1), ("final", 1)]


def test_approve_final_reject_needs_reason_and_writes_nothing(conn: sqlite3.Connection) -> None:
    """T-24, BR-15, AC-09.2: 반려 사유가 없으면 아무것도 쓰지 않는다."""
    with pytest.raises(ReasonRequired):
        _approve(conn, "rejected", "  ")
    assert conn.execute("SELECT count(*) FROM approval").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM approval_check_item").fetchone() == (0,)
    _approve(conn, "rejected", "빈 목록 문구 수정 후 재승인")
    assert conn.execute("SELECT decision, comment FROM approval").fetchone() == (
        "rejected",
        "빈 목록 문구 수정 후 재승인",
    )


# ---------------------------------------------------------------- 명령 (실제 git)


def _git(root: Path, *args: str) -> str:
    return run_in(["git", "-c", "user.email=sf@example.invalid", "-c", "user.name=sf", *args],
                  root).stdout.strip()  # fmt: skip


def _commit_file(world: dict[str, Any], rel: str, text: str) -> str:
    path = world["root"] / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(world["root"], "add", "-A")
    _git(world["root"], "commit", "-qm", f"change {rel}")
    return _git(world["root"], "rev-parse", "HEAD")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db = tmp_path / "state" / "factory.db"
    monkeypatch.setenv("SF_DB", str(db))
    monkeypatch.setenv("SF_APPROVER", "이품질")
    root = tmp_path / "work" / PKG
    (root / "backend").mkdir(parents=True)
    (root / "backend" / "manage.py").write_text("# 백엔드\n", encoding="utf-8")
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "x")
    commit = _git(root, "rev-parse", "HEAD")
    monkeypatch.chdir(root)
    db.parent.mkdir(parents=True)
    conn = open_store(db)
    _seed_package(conn)
    conn.commit()
    conn.close()
    asked: list[str] = []
    answers: list[str] = []
    tracker = FakeTracker()

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return answers.pop(0)

    monkeypatch.setattr(cli, "ask_user", ask)
    monkeypatch.setattr(cli, "make_issue_tracker", lambda: tracker)
    return {"db": db, "root": root, "commit": commit, "answers": answers, "asked": asked,
            "tracker": tracker}  # fmt: skip


def _seed_backend(world: dict[str, Any], commit: str | None = None, invalid: bool = False) -> None:
    """backend 승인 기록을 직접 남긴다 (승인 커밋은 기본이 처음 커밋)."""
    commit = commit or world["commit"]
    tree = _git(world["root"], "rev-parse", f"{commit}:backend")
    conn = open_store(world["db"])
    repo = SqliteApprovalRepository(conn)
    approval_id = repo.add_approval(NewApproval(NOW.isoformat(), "backend", "commit", commit, tree,
                                                "이품질", "approved", None))  # fmt: skip
    if invalid:
        repo.invalidate(approval_id, (NOW + timedelta(minutes=1)).isoformat())
    conn.commit()
    conn.close()


def _seed_e2e(world: dict[str, Any], verdict: str = "pass", commit: str | None = None,
              run_key: str = "RUN-20270210-4", minutes: int = 0) -> None:  # fmt: skip
    conn = open_store(world["db"])
    _add_e2e(conn, commit or world["commit"], verdict, run_key, NOW + timedelta(minutes=minutes))
    conn.close()


def _ready(world: dict[str, Any]) -> None:
    _seed_backend(world)
    _seed_e2e(world)


def _no_questions(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> str:
    """종료 3, 입력 함수가 불리지 않음, approval 기록 없음을 확인하고 출력을 돌려준다."""
    assert cli.main(["approve", "final"]) == 3
    out = capsys.readouterr().out
    assert world["asked"] == []
    conn = open_store(world["db"])
    try:
        assert conn.execute("SELECT count(*) FROM approval WHERE stage = 'final'").fetchone() == (
            0,
        )
    finally:
        conn.close()
    return out


def test_cli_final_without_backend_approval(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, BR-16: backend 승인이 없으면 거부, 다음 할 일 sf approve backend."""
    _seed_e2e(world)
    out = _no_questions(world, capsys)
    assert "backend 승인" in out and "없" in out
    assert "sf approve backend" in out.splitlines()[-1]
    assert out.splitlines()[-1].startswith("다음: ")


def test_cli_final_with_invalidated_backend_approval(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, BR-14: 무효가 된 backend 승인은 승인으로 치지 않는다."""
    _seed_backend(world, invalid=True)
    _seed_e2e(world)
    out = _no_questions(world, capsys)
    assert "무효" in out
    assert "sf approve backend" in out.splitlines()[-1]


def test_cli_final_rechecks_backend_change_before_final(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, BR-14, T-22: 승인 뒤 backend 모델이 바뀌었으면 승인을 무효로 하고 거부한다."""
    _seed_backend(world)
    head = _commit_file(world, "backend/apps/records/models.py", "# 모델\n")
    _seed_e2e(world, commit=head)
    out = _no_questions(world, capsys)
    assert "무효" in out and "backend/apps/records/models.py" in out
    conn = open_store(world["db"])
    try:
        row = conn.execute("SELECT invalidated_at IS NOT NULL FROM approval").fetchone()
    finally:
        conn.close()
    assert row == (1,)


def test_cli_final_without_e2e_record_for_head(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, BR-16: HEAD 커밋에 e2e 기록이 없으면 거부, 다음 할 일 sf gate e2e."""
    _seed_backend(world)
    out = _no_questions(world, capsys)
    assert "E2E" in out
    assert out.splitlines()[-1].startswith("다음: ") and "sf gate e2e" in out.splitlines()[-1]


def test_cli_final_last_e2e_failed(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24: HEAD 의 마지막 e2e 가 fail 이면 이전 pass 가 있어도 거부."""
    _seed_backend(world)
    _seed_e2e(world, "pass", run_key="RUN-20270210-4", minutes=0)
    _seed_e2e(world, "fail", run_key="RUN-20270210-5", minutes=5)
    out = _no_questions(world, capsys)
    assert "E2E" in out and "실패" in out
    assert "sf gate e2e" in out.splitlines()[-1]


def test_cli_final_e2e_pass_only_for_other_commit(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, 대상=커밋: 다른 커밋의 e2e 통과는 소용없다."""
    _seed_backend(world)
    _seed_e2e(world, "pass", commit="0" * 40)
    out = _no_questions(world, capsys)
    assert "E2E" in out and "sf gate e2e" in out.splitlines()[-1]


def test_cli_final_uncommitted_changes(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24: 커밋하지 않은 변경이 있으면 거부."""
    _ready(world)
    (world["root"] / "backend" / "scratch.txt").write_text("임시\n", encoding="utf-8")
    out = _no_questions(world, capsys)
    assert "커밋하지 않은 변경" in out


def test_cli_final_shows_every_shortfall(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, WF-F07: 여러 개 모자라면 모두 보이고 다음 할 일도 모두 담는다."""
    (world["root"] / "scratch.txt").write_text("임시\n", encoding="utf-8")
    out = _no_questions(world, capsys)
    assert "backend 승인" in out and "E2E" in out and "커밋하지 않은 변경" in out
    last = out.splitlines()[-1]
    assert "sf approve backend" in last and "sf gate e2e" in last


def test_cli_final_ignores_sf_folder_changes(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24: .sf/ 아래 기록은 커밋하지 않은 변경이 아니다 (sf gate e2e 와 같은 규칙)."""
    _ready(world)
    runs = world["root"] / ".sf" / "runs" / "RUN-20270210-4"
    runs.mkdir(parents=True)
    (runs / "pytest.txt").write_text("출력\n", encoding="utf-8")
    world["answers"] += ["1"] * 6 + ["승인"]
    assert cli.main(["approve", "final"]) == 0


def test_cli_final_backend_commit_may_differ_from_head(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, AC-09.3: backend 승인 뒤 화면용 파일만 바뀌면 승인이 유지되어 통과한다."""
    _seed_backend(world)
    head = _commit_file(world, "backend/apps/records/views.py", "# 화면\n")
    assert head != world["commit"]
    _seed_e2e(world, commit=head)
    world["answers"] += ["1"] * 6 + ["승인"]
    assert cli.main(["approve", "final"]) == 0
    out = capsys.readouterr().out
    assert f"backend 승인 {world['commit'][:12]}" in out
    conn = open_store(world["db"])
    try:
        rows = conn.execute("SELECT stage, target_ref, invalidated_at FROM approval").fetchall()
    finally:
        conn.close()
    assert rows == [("backend", world["commit"], None), ("final", head, None)]


def test_cli_final_approve_flow_and_output(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, WF-F07: 머리, 자동 검사 요약, 항목별 답, 건너뜀 의견 다시 묻기, 실패 새 이슈."""
    _ready(world)
    answers = world["answers"]
    answers += ["1", "3", "", "스크린샷 폴더를 못 열었음", "2", "빈 목록 문구가 다름"]
    answers += ["1", "1", "1", "승인"]
    assert cli.main(["approve", "final"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    short = world["commit"][:12]
    assert lines[0].startswith("sf approve final · edu-record")
    assert f"대상 커밋 {short}" in out and "승인자 이품질" in out
    assert f"backend 승인 {short}" in out
    assert "E2E 관문 [통과] (RUN-20270210-4" in out
    assert "  2. 건너뜀  스크린샷 폴더를 못 열었음" in out
    assert "  3. 실패  빈 목록 문구가 다름  → 새 이슈 #41" in out
    assert "[기록] 승인" in out
    assert lines[-1].startswith("다음: ")
    assert len(world["tracker"].created) == 1
    assert FINAL_CHECKLIST[2][:10] in world["tracker"].created[0][0]
    conn = open_store(world["db"])
    try:
        stage, kind, ref, tree, decision = conn.execute(
            "SELECT stage, target_kind, target_ref, target_hash, decision FROM approval "
            "WHERE stage = 'final'"
        ).fetchone()
        count = conn.execute("SELECT count(*) FROM approval_check_item").fetchone()[0]
        skipped = conn.execute(
            "SELECT comment FROM approval_check_item WHERE item_no = 2"
        ).fetchone()[0]
    finally:
        conn.close()
    assert (stage, kind, ref, tree, decision) == ("final", "commit", world["commit"],
                                                  world["commit"], "approved")  # fmt: skip
    assert count == 6 and skipped == "스크린샷 폴더를 못 열었음"


def test_cli_final_approve_json_and_next_build_kit(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24: --json data 와 승인 뒤 다음 할 일 sf build-kit."""
    _ready(world)
    world["answers"] += ["통과"] * 6 + ["승인"]
    assert cli.main(["approve", "final", "--json", "--comment", "확인 완료"]) == 0
    data = json.loads(capsys.readouterr().out)
    body = data["data"]
    assert data["command"] == "approve final"
    assert body["target"] == world["commit"] and body["approver"] == "이품질"
    assert body["backend"] == {"commit": world["commit"]}
    assert body["e2e"] == {"run_key": "RUN-20270210-4", "commit": world["commit"]}
    assert body["decision"] == "approved" and body["comment"] == "확인 완료"
    assert [i["item_no"] for i in body["items"]] == [1, 2, 3, 4, 5, 6]
    assert body["items"][0]["text"] == FINAL_CHECKLIST[0]
    assert {i["result"] for i in body["items"]} == {"pass"}
    assert data["next"] == "sf build-kit"


def test_cli_final_reject_with_option_skips_decision_prompt(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, AC-09.2: --reject --comment 는 결정을 묻지 않고 반려, 실패 항목은 새 이슈."""
    _ready(world)
    world["answers"] += ["2", "문구가 다름"] + ["1"] * 5
    assert cli.main(["approve", "final", "--reject", "--comment", "문구 수정 후 재승인"]) == 0
    out = capsys.readouterr().out
    assert len(world["asked"]) == 7
    assert "[기록] 반려 · 실패 항목 1 은 새 이슈로 만들었습니다" in out
    last = out.splitlines()[-1]
    assert "#41" in last and "sf run" in last and "sf gate e2e" in last
    conn = open_store(world["db"])
    try:
        row = conn.execute(
            "SELECT stage, decision, comment FROM approval WHERE stage = 'final'"
        ).fetchone()
    finally:
        conn.close()
    assert row == ("final", "rejected", "문구 수정 후 재승인")


def test_cli_final_reject_without_reason(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-24, BR-15: 반려 사유가 비면 종료 3, 기록 없음."""
    _ready(world)
    world["answers"] += ["1"] * 6 + ["반려", " "]
    assert cli.main(["approve", "final"]) == 3
    assert "BR-15" in capsys.readouterr().out
    conn = open_store(world["db"])
    try:
        assert conn.execute("SELECT count(*) FROM approval WHERE stage = 'final'").fetchone() == (
            0,
        )
    finally:
        conn.close()


def test_cli_final_outside_git(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    import shutil

    shutil.rmtree(world["root"] / ".git")
    assert cli.main(["approve", "final"]) == 3
    assert "git 저장소가 아닙니다" in capsys.readouterr().out
    assert world["asked"] == []
