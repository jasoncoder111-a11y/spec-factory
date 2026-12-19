"""T-12 문서 승인 (sf approve <문서>) 도메인·유스케이스·명령 테스트 (실제 SQLite, 가짜 입력).

관련: T-12, F-09, AC-09.1·09.2·09.3·09.5, BR-14, BR-15, WF-F07, 7-cli-spec §3,
ERD approval·approval_finding.
backend 승인(AC-09.6·09.7, approval_check_item)은 검수 모델 의견을 내는 T-19 뒤에 붙인다.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import io
import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

import sf.cli as cli
from sf.adapters.store import SqliteApprovalRepository, SqliteSpecRepository, open_store
from sf.approval.domain import (
    FindingAnswer,
    ReasonRequired,
    document_target,
    stale_approvals,
)
from sf.approval.ports import ApprovalRecord
from sf.approval.services import DocumentApproval, approve_document, invalidate_changed
from sf.spec.review import parse_report_findings, parse_review, review_report
from tests.t09_docs import DOMAIN, replaced, valid_docs

PKG = "demo"
NOW = datetime(2027, 1, 6, 10, 0, tzinfo=UTC)
LATER = datetime(2027, 1, 7, 10, 0, tzinfo=UTC)
FINDINGS = [
    {"criterion": "clarity", "location": "§1 BR-01", "problem": "학번 형식이 없음",
     "fix": "자릿수를 적을 것"},
    {"criterion": "verifiability", "location": "§1", "problem": "검증 기준 없음",
     "fix": "판정 기준을 적을 것"},
]  # fmt: skip
SCORES = {
    "completeness": 4,
    "clarity": 3,
    "traceability": 5,
    "verifiability": 3,
    "maintainability": 4,
}
_OPEN: list[sqlite3.Connection] = []


@pytest.fixture(autouse=True)
def _close_connections() -> Iterator[None]:
    yield
    while _OPEN:
        _OPEN.pop().close()


def _report_text() -> str:
    review = parse_review(json.dumps({"scores": SCORES, "findings": FINDINGS}))
    return review_report(DOMAIN, "v0.1", "gpt-oss-20b", "qwen3.6-35b-a3b", review)


# ---------------------------------------------------------------- 도메인


def test_report_findings_round_trip() -> None:
    """AC-09.5: 평가 보고서에서 지적을 다시 읽는다 (기준·위치·문제·고칠 방향)."""
    findings = parse_report_findings(_report_text())
    assert [(f.criterion, f.location, f.problem, f.fix) for f in findings] == [
        ("clarity", "§1 BR-01", "학번 형식이 없음", "자릿수를 적을 것"),
        ("verifiability", "§1", "검증 기준 없음", "판정 기준을 적을 것"),
    ]


def test_report_without_findings_reads_empty() -> None:
    review = parse_review(json.dumps({"scores": SCORES, "findings": []}))
    text = review_report(DOMAIN, "v0.1", "gpt-oss-20b", "qwen3.6-35b-a3b", review)
    assert parse_report_findings(text) == ()


@pytest.mark.parametrize("answer", ["not_applied", "skipped"])
def test_finding_answer_needs_reason_unless_applied(answer: str) -> None:
    """AC-09.5, BR-15: 반영 안 함·건너뜀은 사유가 있어야 한다."""
    with pytest.raises(ReasonRequired):
        FindingAnswer.of("지적", answer, "  ")
    assert FindingAnswer.of("지적", answer, "다음 버전에서").reason


def test_skipped_is_recorded_as_not_applied_with_marked_reason() -> None:
    """ERD approval_finding.decision 은 applied·not_applied 두 값이라 건너뜀은 사유에 표시한다."""
    answer = FindingAnswer.of("지적", "skipped", "범위 밖")
    assert (answer.decision, answer.reason) == ("not_applied", "건너뜀: 범위 밖")
    applied = FindingAnswer.of("지적", "applied", "")
    assert (applied.decision, applied.reason) == ("applied", None)


def test_unknown_answer_is_rejected() -> None:
    with pytest.raises(ValueError, match="maybe"):
        FindingAnswer.of("지적", "maybe", "")


def test_document_target_names_file_and_version() -> None:
    """AC-09.1: 대상은 문서 버전."""
    assert document_target(DOMAIN, "v0.3") == "1-domain-definition.md@v0.3"


def _approval(target: str, digest: str, invalidated: str | None = None) -> ApprovalRecord:
    return ApprovalRecord("a1", "domain", "document", target, digest, "approved", invalidated)


def test_stale_approvals_are_those_whose_document_hash_changed() -> None:
    """BR-14, AC-09.3: 같은 문서의 현재 해시와 다르면 무효 대상."""
    current = {DOMAIN: "h2"}
    assert stale_approvals([_approval("1-domain-definition.md@v0.1", "h1")], current) == ["a1"]
    assert stale_approvals([_approval("1-domain-definition.md@v0.1", "h2")], current) == []
    assert stale_approvals([_approval("1-domain-definition.md@v0.1", "h1", "x")], current) == []
    assert stale_approvals([_approval("2-PRD.md@v0.1", "h1")], current) == []


# ---------------------------------------------------------------- 유스케이스


def _db(tmp_path: Path) -> sqlite3.Connection:
    conn = open_store(tmp_path / "factory.db")
    _OPEN.append(conn)
    return conn


def _approval_request(**changes: object) -> DocumentApproval:
    values: dict[str, object] = {
        "stage": "domain",
        "target_ref": document_target(DOMAIN, "v0.1"),
        "target_hash": "h1",
        "approver": "이품질",
        "decision": "approved",
        "comment": None,
        "answers": [FindingAnswer.of("학번 형식이 없음", "applied", "")],
    }
    values.update(changes)
    return DocumentApproval(**values)  # type: ignore[arg-type]


def test_approve_document_records_approval_and_findings(tmp_path: Path) -> None:
    """AC-09.1·09.5: 승인자·시각·대상·결정과 지적별 반영 여부가 남는다."""
    conn = _db(tmp_path)
    repo = SqliteApprovalRepository(conn)
    answers = [
        FindingAnswer.of("학번 형식이 없음", "applied", ""),
        FindingAnswer.of("검증 기준 없음", "not_applied", "T-03 에서 다룸"),
    ]
    approve_document(repo, _approval_request(answers=answers), clock=lambda: NOW)
    row = conn.execute(
        "SELECT stage, target_kind, target_ref, target_hash, approver, decision, decided_at "
        "FROM approval"
    ).fetchone()
    assert tuple(row) == (
        "domain",
        "document",
        "1-domain-definition.md@v0.1",
        "h1",
        "이품질",
        "approved",
        NOW.isoformat(),
    )
    findings = conn.execute(
        "SELECT finding_text, decision, reason FROM approval_finding ORDER BY finding_text DESC"
    ).fetchall()
    assert [tuple(f) for f in findings] == [
        ("학번 형식이 없음", "applied", None),
        ("검증 기준 없음", "not_applied", "T-03 에서 다룸"),
    ]


def test_reject_without_comment_is_refused(tmp_path: Path) -> None:
    """AC-09.2, BR-15: 사유 없는 반려는 기록하지 않는다."""
    conn = _db(tmp_path)
    with pytest.raises(ReasonRequired):
        approve_document(
            SqliteApprovalRepository(conn),
            _approval_request(decision="rejected", comment=" "),
            clock=lambda: NOW,
        )
    assert conn.execute("SELECT COUNT(*) FROM approval").fetchone()[0] == 0


def test_invalidate_changed_marks_stale_document_approvals(tmp_path: Path) -> None:
    """BR-14, AC-09.3: 문서가 바뀌면(해시 다름) 승인이 무효가 되고 바뀐 단계를 돌려준다."""
    conn = _db(tmp_path)
    repo = SqliteApprovalRepository(conn)
    approve_document(repo, _approval_request(), clock=lambda: NOW)
    assert invalidate_changed(repo, {DOMAIN: "h1"}, clock=lambda: LATER) == []
    assert invalidate_changed(repo, {DOMAIN: "h2"}, clock=lambda: LATER) == ["domain"]
    invalidated = conn.execute("SELECT invalidated_at FROM approval").fetchone()[0]
    assert invalidated == LATER.isoformat()
    assert invalidate_changed(repo, {DOMAIN: "h3"}, clock=lambda: LATER) == []


# ---------------------------------------------------------------- 명령


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewed: bool = True) -> Path:
    """문서 8종이 반입된 프로젝트. reviewed 면 도메인정의서 v0.1 평가 기록과 보고서가 있다."""
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    monkeypatch.setenv("SF_APPROVER", "이품질")
    root = tmp_path / "work" / PKG
    (root / "docs").mkdir(parents=True)
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    docs = valid_docs()
    for name, text in docs.items():
        (root / "docs" / name).write_text(text, encoding="utf-8")
    conn = open_store(tmp_path / "state" / "factory.db")
    try:
        from sf.spec.services import ingest_package

        ingest_package(SqliteSpecRepository(conn), PKG, str(root), docs, clock=lambda: NOW)
        if reviewed:
            (root / "docs" / "reviews").mkdir()
            path = "docs/reviews/1-domain-definition.v0.1.md"
            (root / path).write_text(_report_text(), encoding="utf-8")
            doc_id = conn.execute("SELECT id FROM spec_document WHERE kind = 'domain'").fetchone()[
                0
            ]
            for n, criterion in enumerate(SCORES):
                conn.execute(
                    "INSERT INTO review VALUES (?, ?, ?, 'gpt-oss-20b', ?, ?, ?, ?)",
                    (f"r{n}", NOW.isoformat(), doc_id, criterion, SCORES[criterion],
                     sum(1 for f in FINDINGS if f["criterion"] == criterion), path),
                )  # fmt: skip
            conn.execute("UPDATE spec_document SET status = 'reviewed' WHERE kind = 'domain'")
    finally:
        conn.close()
    monkeypatch.chdir(root)
    return root


def _answers(monkeypatch: pytest.MonkeyPatch, replies: list[str]) -> list[str]:
    prompts: list[str] = []
    queue = list(replies)

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return queue.pop(0)

    monkeypatch.setattr(cli, "ask_user", ask)
    return prompts


def _rows(tmp_path: Path, sql: str) -> list[tuple[object, ...]]:
    conn = _db(tmp_path / "state")
    return [tuple(r) for r in conn.execute(sql).fetchall()]


def test_cli_approve_asks_each_finding_and_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """WF-F07, AC-09.5: 지적을 한 줄씩 묻고(반영함/반영 안 함/건너뜀), 승인 기록, 문서 approved."""
    _project(tmp_path, monkeypatch)
    prompts = _answers(monkeypatch, ["1", "3", "범위 밖", "승인"])
    assert cli.main(["approve", "domain"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("sf approve · demo · RUN-")
    assert "대상 1-domain-definition.md v0.1 · 승인자 이품질" in out
    assert "최신 평가: gpt-oss-20b · 지적 2건" in out
    assert any("§1 BR-01 학번 형식이 없음" in p for p in prompts)
    assert "[기록] 승인" in out
    assert out.splitlines()[-1] == "다음: sf review prd"
    assert _rows(tmp_path, "SELECT decision, comment FROM approval") == [("approved", None)]
    assert _rows(
        tmp_path, "SELECT decision, reason, review_id FROM approval_finding ORDER BY decision"
    ) == [("applied", None, "r1"), ("not_applied", "건너뜀: 범위 밖", "r3")]
    assert _rows(tmp_path, "SELECT status FROM spec_document WHERE kind = 'domain'") == [
        ("approved",)
    ]


def test_cli_reject_with_comment_option_skips_questions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """7-cli-spec §3: --reject --comment 면 지적만 묻고 결정은 묻지 않는다. 문서는 그대로."""
    _project(tmp_path, monkeypatch)
    _answers(monkeypatch, ["1", "1"])
    assert cli.main(["approve", "domain", "--reject", "--comment", "형식 보완 후 재승인"]) == 0
    assert "[기록] 반려" in capsys.readouterr().out
    assert _rows(tmp_path, "SELECT decision, comment FROM approval") == [
        ("rejected", "형식 보완 후 재승인")
    ]
    assert _rows(tmp_path, "SELECT status FROM spec_document WHERE kind = 'domain'") == [
        ("reviewed",)
    ]


def test_cli_reject_without_reason_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-09.2, BR-15: 반려 사유를 비우면 종료 3, 기록 없음."""
    _project(tmp_path, monkeypatch)
    _answers(monkeypatch, ["1", "1", "반려", ""])
    assert cli.main(["approve", "domain"]) == 3
    assert "BR-15" in capsys.readouterr().out
    assert _rows(tmp_path, "SELECT COUNT(*) FROM approval") == [(0,)]


def test_cli_not_applied_without_reason_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-09.5: 반영 안 함에 사유가 없으면 종료 3."""
    _project(tmp_path, monkeypatch)
    _answers(monkeypatch, ["2", ""])
    assert cli.main(["approve", "domain"]) == 3
    assert "사유" in capsys.readouterr().out
    assert _rows(tmp_path, "SELECT COUNT(*) FROM approval_finding") == [(0,)]


def test_cli_approve_input_ends_early_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-21: 답하는 도중 입력이 끝나면(EOF) 트레이스백 없이 종료 3, 기록 없음."""
    _project(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO("1\n"))
    assert cli.main(["approve", "domain"]) == 3
    out = capsys.readouterr().out
    assert "입력이 끝나" in out
    assert out.splitlines()[-1] == "다음: 답을 끝까지 넣어 다시 sf approve domain"
    assert _rows(tmp_path, "SELECT COUNT(*) FROM approval") == [(0,)]
    assert _rows(tmp_path, "SELECT COUNT(*) FROM approval_finding") == [(0,)]


def test_cli_approve_without_review_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """7-cli-spec §3: 평가가 없으면 종료 3, sf review 를 안내한다."""
    _project(tmp_path, monkeypatch, reviewed=False)
    _answers(monkeypatch, [])
    assert cli.main(["approve", "domain"]) == 3
    out = capsys.readouterr().out
    assert "평가" in out
    assert out.splitlines()[-1] == "다음: sf review domain"


def test_cli_approve_new_version_needs_new_review_and_invalidates_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BR-14, AC-09.3: 승인 뒤 문서가 새 버전이 되면 승인은 무효, 새 버전은 평가부터."""
    root = _project(tmp_path, monkeypatch)
    _answers(monkeypatch, ["1", "1", "승인"])
    assert cli.main(["approve", "domain"]) == 0
    doc = root / "docs" / DOMAIN
    doc.write_text(
        replaced({DOMAIN: doc.read_text(encoding="utf-8")}, DOMAIN, "v0.1", "v0.2")[DOMAIN],
        encoding="utf-8",
    )
    capsys.readouterr()
    assert cli.main(["approve", "domain"]) == 3
    out = capsys.readouterr().out
    assert "[주의] 문서가 바뀌어 승인이 무효가 되었습니다: domain" in out
    assert _rows(tmp_path, "SELECT invalidated_at IS NOT NULL FROM approval") == [(1,)]


def test_cli_approve_json_envelope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """NFR-15: --json 은 sf.v1 봉투, data 에 결정·대상·지적 답."""
    _project(tmp_path, monkeypatch)
    _answers(monkeypatch, ["1", "2", "다음 버전", "승인"])
    assert cli.main(["approve", "domain", "--json"]) == 0
    body = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert body["schema"] == "sf.v1"
    assert body["data"]["decision"] == "approved"
    assert body["data"]["target"] == "1-domain-definition.md@v0.1"
    assert [a["decision"] for a in body["data"]["findings"]] == ["applied", "not_applied"]


def test_cli_unknown_choice_is_asked_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """WF-F07: 1·2·3 밖의 답은 다시 묻는다."""
    _project(tmp_path, monkeypatch)
    prompts = _answers(monkeypatch, ["x", "1", "1", "아무거나", "승인"])
    assert cli.main(["approve", "domain"]) == 0
    assert len([p for p in prompts if "§1 BR-01" in p]) == 2
    assert len([p for p in prompts if "결정" in p]) == 2


def test_ask_user_reads_standard_input(monkeypatch: pytest.MonkeyPatch) -> None:
    """조립: 기본 입력은 표준 입력 한 줄."""
    monkeypatch.setattr("builtins.input", lambda prompt: f"답:{prompt}")
    assert cli.ask_user("질문 > ") == "답:질문 > "
