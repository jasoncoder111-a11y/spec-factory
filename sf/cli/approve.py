"""sf approve <문서>: 문서 승인 조립과 출력 (T-12, F-09, WF-F07, 7-cli-spec §3).

관련: AC-09.1·09.2·09.3·09.5, BR-14, BR-15.

지적마다 반영함·반영 안 함·건너뜀을 묻고, 결정(승인·반려)을 받아 기록한다.
backend 승인은 sf/cli/approve_backend.py, final 승인은 sf/cli/approve_final.py (T-24).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sf.adapters.store import SqliteApprovalRepository, SqliteSpecRepository
from sf.approval.domain import Decision, FindingAnswer, ReasonRequired, document_target
from sf.approval.services import DocumentApproval, approve_document, invalidate_changed
from sf.cli.check import DOCS_DIR, _read_docs
from sf.cli.output import LABELS, Item, Report, header
from sf.cli.project import Project, usage_error
from sf.spec.domain import DOCUMENT_FILES, DOCUMENT_KINDS, parse_document
from sf.spec.review import REVIEW_CRITERIA, ReviewFinding, parse_report_findings
from sf.spec.services import LatestReview, NoReview, latest_review, mark_document_approved

_CHOICES = {
    "1": "applied",
    "반영함": "applied",
    "2": "not_applied",
    "반영 안 함": "not_applied",
    "3": "skipped",
    "건너뜀": "skipped",
}
_DECISIONS: dict[str, Decision] = {"승인": "approved", "반려": "rejected"}
_DECISION_TEXT = {"approved": "승인", "rejected": "반려"}


@dataclass(frozen=True)
class ApproveOptions:
    """sf approve 인자와 바깥 값: 문서 종류, --reject, --comment, 승인자, 입력 함수, 시계."""

    kind: str
    reject: bool
    comment: str | None
    approver: str
    ask: Callable[[str], str]
    clock: Callable[[], datetime]


def _choose[T](ask: Callable[[str], str], prompt: str, choices: dict[str, T]) -> T:
    """정해진 답이 나올 때까지 다시 묻는다."""
    while True:
        answer = ask(prompt).strip()
        if answer in choices:
            return choices[answer]


def input_ended(report: Report, stage: str) -> None:
    """답하는 도중 입력이 끝났다(EOF). 답을 모두 받은 뒤에 기록하므로 남은 기록은 없다."""
    message = "입력이 끝나 승인을 기록하지 않았습니다"
    usage_error(report, message, f"답을 끝까지 넣어 다시 sf approve {stage}")


def _ask_findings(
    findings: tuple[ReviewFinding, ...], latest: LatestReview, ask: Callable[[str], str]
) -> list[FindingAnswer]:
    answers = []
    for n, f in enumerate(findings, start=1):
        text = f"{f.location} {f.problem} → {f.fix}"
        prompt = (
            f"지적 {n}/{len(findings)} [{REVIEW_CRITERIA[f.criterion]}] {text}\n"
            "  1 반영함 / 2 반영 안 함 / 3 건너뜀 > "
        )
        choice = _choose(ask, prompt, _CHOICES)
        reason = "" if choice == "applied" else ask("  사유 (필수) > ")
        answers.append(FindingAnswer.of(text, choice, reason, latest.review_ids.get(f.criterion)))
    return answers


def _decide(options: ApproveOptions) -> tuple[Decision, str | None]:
    decision: Decision = (
        "rejected" if options.reject else _choose(options.ask, "결정 [승인/반려] > ", _DECISIONS)
    )
    if decision == "approved":
        return decision, options.comment
    return decision, options.comment or options.ask("반려 사유 (필수) > ")


def _next_step(kind: str, decision: Decision) -> str:
    if decision == "rejected":
        return f"고친 뒤 sf review {kind}"
    kinds = list(DOCUMENT_KINDS.values())
    position = kinds.index(kind)
    return "sf check" if position == len(kinds) - 1 else f"sf review {kinds[position + 1]}"


def run_approve(
    report: Report, project: Project, conn: sqlite3.Connection, options: ApproveOptions
) -> None:
    """문서 하나의 승인·반려를 기록한다. 바뀐 문서의 이전 승인은 먼저 무효로 한다 (BR-14)."""
    files = _read_docs(project)
    filename = DOCUMENT_FILES[options.kind]
    if filename not in files:
        usage_error(
            report, f"문서가 없습니다: {DOCS_DIR}/{filename}", "sf new 로 만든 폴더에서 실행"
        )
        return
    current = {name: parse_document(name, text).content_hash for name, text in files.items()}
    changed = invalidate_changed(SqliteApprovalRepository(conn), current, options.clock)
    if changed:
        report.items.append(
            Item("warn", f"문서가 바뀌어 승인이 무효가 되었습니다: {', '.join(changed)}")
        )
    spec = SqliteSpecRepository(conn)
    try:
        latest = latest_review(spec, project.name, filename, files[filename])
    except NoReview as exc:
        usage_error(report, str(exc), f"sf review {options.kind}")
        return
    report_file = project.root / latest.report_path
    findings = (
        parse_report_findings(report_file.read_text(encoding="utf-8"))
        if report_file.is_file()
        else ()
    )
    report.data = {
        "target": document_target(filename, latest.version),
        "approver": options.approver,
        "reviewer_model": latest.reviewer_model,
        "finding_count": len(findings),
    }
    _record(report, project, conn, options, (latest, findings))


def _record(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    options: ApproveOptions,
    reviewed: tuple[LatestReview, tuple[ReviewFinding, ...]],
) -> None:
    latest, findings = reviewed
    try:
        answers = _ask_findings(findings, latest, options.ask)
        decision, comment = _decide(options)
        request = DocumentApproval(
            options.kind,
            report.data["target"],
            latest.content_hash,
            options.approver,
            decision,
            comment,
            answers,
        )
        approve_document(SqliteApprovalRepository(conn), request, options.clock)
    except ReasonRequired as exc:
        usage_error(report, f"{exc} (BR-15)", f"사유를 적어 다시 sf approve {options.kind}")
        return
    except EOFError:
        input_ended(report, options.kind)
        return
    if decision == "approved":
        mark_document_approved(
            SqliteSpecRepository(conn), project.name, latest.filename, latest.version
        )
    report.data.update(
        decision=decision,
        comment=comment,
        findings=[
            {"finding": a.finding_text, "decision": a.decision, "reason": a.reason} for a in answers
        ],
    )
    report.next = _next_step(options.kind, decision)


def render_approve(report: Report, verbose: bool = False) -> str:
    """WF-F07(문서 승인): 대상·승인자, 최신 평가, 판정 줄, [기록] 결정, 다음."""
    data = report.data
    lines = [header(report)]
    if "target" in data:
        target = data["target"].replace("@", " ")
        lines.append(f"대상 {target} · 승인자 {data['approver']}")
        lines.append(f"최신 평가: {data['reviewer_model']} · 지적 {data['finding_count']}건")
    lines.append("")
    lines.extend(f"{LABELS[i.verdict]} {i.message}" for i in report.items)
    if "decision" in data:
        answered = sum(1 for f in data["findings"] if f["decision"] == "applied")
        lines.append(
            f"[기록] {_DECISION_TEXT[data['decision']]} · 지적 {len(data['findings'])}건 중"
            f" 반영 {answered}건"
        )
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)
