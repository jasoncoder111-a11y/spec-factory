"""sf approve final: final 승인과 수동 확인 목록 (T-24, F-09, WF-F07, 7-cli-spec §5).

관련: AC-09.1·09.2·09.3·09.4·09.6, BR-14, BR-15, BR-16.

대상은 지금 HEAD 커밋이다. 커밋하지 않은 변경(.sf/ 제외)이 없고, 유효한 backend 승인과
HEAD 의 E2E 관문 통과가 있어야 목록을 띄운다. 모자라면 묻지 않고 모자란 것을 모두 알린다(종료 3).
묻기·실패 항목 → 새 이슈·반려 사유·출력은 sf approve backend 와 같다.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from sf.adapters.git import GitWorkspace, backend_target
from sf.adapters.store import (
    SqliteApprovalRepository,
    SqliteGateRepository,
    SqliteIssueRepository,
)
from sf.approval.domain import (
    FINAL_CHECKLIST,
    STAGE_FINAL,
    CheckAnswer,
    ReasonRequired,
    backend_approval_state,
    final_shortfalls,
    valid_backend_approval,
)
from sf.approval.services import FinalApproval, approve_final
from sf.cli.approve import ApproveOptions, _decide, input_ended
from sf.cli.approve_backend import (
    answer_lines,
    ask_item,
    check_backend_approval,
    followup_task,
    stamp_of,
)
from sf.cli.output import DETAIL_INDENT, LABELS, MAX_FAILURES, Item, Report, header
from sf.cli.project import EXIT_USAGE, Project, usage_error
from sf.production.domain import PlanNotApproved
from sf.production.ports import IssueTracker
from sf.production.services import open_followup_issue

REAPPROVE_FINAL = "sf gate e2e 후 sf approve final"


@dataclass(frozen=True)
class _Ready:
    """선행 조건을 갖춘 final 승인 대상: HEAD 커밋, backend 승인 커밋, E2E 실행 ID."""

    commit: str
    backend_commit: str
    e2e_run: str


def _prerequisites(
    report: Report, project: Project, conn: sqlite3.Connection, options: ApproveOptions
) -> _Ready | None:
    """커밋 안 된 변경·backend 승인(무효 확인 뒤)·HEAD 의 E2E 를 본다. 모자라면 알리고 None."""
    target = backend_target(project.root)
    if target is None:
        usage_error(report, "git 저장소가 아닙니다", "프로젝트 폴더에서 sf approve final")
        return None
    commit = target[0]
    report.data.update(target=commit, approver=options.approver)
    git = GitWorkspace(project.root)
    pending = git.uncommitted()
    check_backend_approval(report, conn, git, options.clock)
    records = SqliteApprovalRepository(conn).approvals("commit")
    gate = SqliteGateRepository(conn).latest_e2e_gate(commit)
    e2e = "none" if gate is None else gate[0]
    shortfalls = final_shortfalls(backend_approval_state(records), e2e, bool(pending))
    backend = valid_backend_approval(records)
    if not shortfalls and backend is not None and gate is not None:
        return _Ready(commit, backend.target_ref, gate[1])
    for shortfall in shortfalls:
        detail = _shown(pending) if shortfall.code == "uncommitted" else ()
        report.items.append(Item("fail", f"{shortfall.message} (BR-16)", detail))
    report.next = " · ".join(dict.fromkeys(s.next_step for s in shortfalls))
    report.exit_code = EXIT_USAGE
    return None


def _shown(paths: tuple[str, ...]) -> tuple[str, ...]:
    rest = len(paths) - MAX_FAILURES
    return paths[:MAX_FAILURES] + ((f"외 {rest}개",) if rest > 0 else ())


def run_approve_final(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    options: ApproveOptions,
    make_tracker: Callable[[], IssueTracker | None],
) -> None:
    """final 승인·반려를 기록한다. 선행 조건이 모자라면 묻지 않고 종료 3 (AC-09.4, BR-16)."""
    ready = _prerequisites(report, project, conn, options)
    if ready is None:
        return
    report.data.update(
        backend={"commit": ready.backend_commit},
        e2e={"run_key": ready.e2e_run, "commit": ready.commit},
    )
    total = len(FINAL_CHECKLIST)
    try:
        answers = [ask_item(n, total, text, options.ask) for n, text in
                   enumerate(FINAL_CHECKLIST, start=1)]  # fmt: skip
        decision, comment = _decide(options)
        tracker = make_tracker()

        def open_issue(answer: CheckAnswer, moment: str) -> tuple[str, str]:
            task = followup_task(answer, stamp_of(moment), STAGE_FINAL)
            return open_followup_issue(SqliteIssueRepository(conn), tracker, project.name, task)

        request = FinalApproval(ready.commit, options.approver, decision, comment, answers)
        result = approve_final(SqliteApprovalRepository(conn), request, open_issue,
                               options.clock)  # fmt: skip
    except ReasonRequired as exc:
        usage_error(report, f"{exc} (BR-15)", "사유를 적어 다시 sf approve final")
        return
    except EOFError:
        input_ended(report, STAGE_FINAL)
        return
    except PlanNotApproved:
        usage_error(report, "공장 DB 에 이 프로젝트가 없습니다", "sf check 후 sf plan")
        return
    report.data.update(
        decision=decision,
        comment=comment,
        items=[{"item_no": a.item_no, "text": a.item_text, "result": a.result,
                "comment": a.comment, "issue": result.issues.get(a.item_no)} for a in answers],
    )  # fmt: skip
    report.next = _next_step(decision, list(result.issues.values()))


def _next_step(decision: str, issues: list[str]) -> str:
    """승인이면 sf build-kit, 반려면 새 이슈를 고친 뒤 E2E 관문부터 다시."""
    if decision == "approved":
        return "sf build-kit" if not issues else f"sf build-kit · 새 이슈 {', '.join(issues)}"
    if not issues:
        return f"고친 뒤 {REAPPROVE_FINAL}"
    return f"sf run 으로 {', '.join(issues)} 처리 후 {REAPPROVE_FINAL}"


def render_approve_final(report: Report, verbose: bool = False) -> str:
    """WF-F07(final): 대상 커밋·승인자, 자동 검사 요약, 판정 줄, 항목별 답, [기록], 다음."""
    data = report.data
    lines = [header(report)]
    if "target" in data:
        lines.append(f"대상 커밋 {data['target'][:12]} · 승인자 {data['approver']}")
    if "e2e" in data:
        lines.append(
            f"자동 검사: backend 승인 {data['backend']['commit'][:12]} · "
            f"E2E 관문 [통과] ({data['e2e']['run_key']})"
        )
    lines.append("")
    for item in report.items:
        lines.append(f"{LABELS[item.verdict]} {item.message}")
        lines.extend(DETAIL_INDENT + d for d in item.detail)
    lines.extend(answer_lines(data))
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)
