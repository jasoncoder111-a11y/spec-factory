"""sf approve backend: backend 승인과 수동 확인 목록 (T-12, T-19, F-09, WF-F07, 7-cli-spec §5).

관련: AC-09.1·09.2·09.6·09.7, BR-14, BR-15, BR-16.

이 커밋의 마감 관문(sf gate backend) 통과가 먼저다. 확인 항목은 고정 항목 + 그 관문에서 받은
검토 모델 의견이다. 항목마다 통과·실패·건너뜀을 묻고(건너뜀은 의견 필수),
실패 항목은 새 이슈가 된다.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sf.adapters.git import backend_target
from sf.adapters.store import (
    SqliteApprovalRepository,
    SqliteGateRepository,
    SqliteIssueRepository,
)
from sf.approval.domain import (
    CHECK_RESULTS,
    REAPPROVE_BACKEND,
    STAGE_BACKEND,
    CheckAnswer,
    ReasonRequired,
    backend_checklist,
)
from sf.approval.ports import ChangeHistory
from sf.approval.services import BackendApproval, approve_backend, invalidate_backend
from sf.cli.approve import _DECISION_TEXT, ApproveOptions, _choose, _decide, input_ended
from sf.cli.output import LABELS, MAX_FAILURES, Item, Report, header
from sf.cli.project import RUNS_DIR, Project, usage_error
from sf.gate.backend import ReviewNote
from sf.production.domain import PlanNotApproved, PlanTask
from sf.production.ports import IssueTracker
from sf.production.services import open_followup_issue

_RESULTS = {
    "1": "pass",
    "통과": "pass",
    "2": "fail",
    "실패": "fail",
    "3": "skipped",
    "건너뜀": "skipped",
}
_RESULT_TEXT = dict(zip(CHECK_RESULTS, ("통과", "실패", "건너뜀"), strict=True))
_TITLE_WIDTH = 60
REAPPROVE = REAPPROVE_BACKEND
_FOLLOWUP = {STAGE_BACKEND: ("B", "be"), "final": ("F", "fe")}  # 작업 키 머리, 이슈 영역


def check_backend_approval(
    report: Report,
    conn: sqlite3.Connection,
    history: ChangeHistory,
    clock: Callable[[], datetime],
) -> bool:
    """main 의 backend 가 바뀌었으면 승인을 무효로 하고 까닭을 알린다. 무효로 했으면 True (T-22)."""
    result = invalidate_backend(SqliteApprovalRepository(conn), history, clock)
    if result is None:
        return False
    shown = result.files[:MAX_FAILURES]
    rest = len(result.files) - len(shown)
    why = result.reason or (
        f"승인한 커밋 {result.commit[:12]} 뒤로 main 에서 파일 {len(result.files)}개가 바뀜"
    )
    more = (f"외 {rest}개 (전체: {RUNS_DIR}/{report.run_id}/)",) if rest else ()
    message = f"backend 승인이 무효가 되었습니다 — {why} (BR-14)"
    report.items.append(Item("warn", message, (*shown, *more, f"다시 승인: {REAPPROVE}")))
    report.data["backend_invalidated"] = {
        "commit": result.commit, "files": list(result.files), "reason": result.reason,
    }  # fmt: skip
    return True


def _read_review(project: Project, run_key: str, commit: str) -> tuple[list[ReviewNote], list[str]]:
    """그 관문 실행의 review.json 에서 이 커밋의 의견과 검토하지 않은 파일을 읽는다 (AC-09.7)."""
    path = project.root / RUNS_DIR / run_key / "backend" / "review.json"
    if not path.is_file():
        return [], []
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("commit") != commit:
        return [], []
    notes = [ReviewNote(n["area"], n.get("location"), n["text"]) for n in data.get("notes", [])]
    return notes, [s["path"] for s in data.get("skipped", [])]


def _warn_partial(
    report: Report, skipped: list[str], ask: Callable[[str], str]
) -> Callable[[str], str]:
    """일부만 검토했으면 결과에 남기고, 답하기 전에 보이게 첫 질문 앞에도 붙인다."""
    if not skipped:
        return ask
    notice = (
        f"검토 모델이 일부만 검토했습니다. 검토하지 않은 파일 {len(skipped)}개: "
        f"{', '.join(skipped)}"
    )
    report.items.append(Item("warn", notice))
    pending = [f"[주의] {notice}\n"]
    return lambda prompt: ask((pending.pop() if pending else "") + prompt)


def ask_item(n: int, total: int, text: str, ask: Callable[[str], str]) -> CheckAnswer:
    result = _choose(ask, f"{n:>2}/{total}. {text}\n    1 통과 / 2 실패 / 3 건너뜀 > ", _RESULTS)
    if result == "pass":
        return CheckAnswer.of(n, text, result, "")
    label = "의견 (필수) > " if result == "skipped" else "의견 (새 이슈 내용) > "
    while True:
        try:
            return CheckAnswer.of(n, text, result, ask(f"    {label}"))
        except ReasonRequired:
            continue


def followup_task(answer: CheckAnswer, stamp: str, stage: str = STAGE_BACKEND) -> PlanTask:
    """실패 항목 → 새 이슈 작업 (AC-09.6). 작업 키는 승인 시각과 항목 번호."""
    prefix, area = _FOLLOWUP[stage]
    key = f"{prefix}{stamp}-{answer.item_no:02d}"
    title = answer.item_text if len(answer.item_text) <= _TITLE_WIDTH else (
        answer.item_text[: _TITLE_WIDTH - 1] + "…"
    )  # fmt: skip
    conditions = (answer.item_text, f"승인자 의견: {answer.comment or '없음'}")
    return PlanTask(key, f"{stage} 확인 실패: {title}", area, "중", (), (), conditions, False)


def stamp_of(moment: str) -> str:
    return "".join(ch for ch in moment[:19] if ch.isdigit())


def run_approve_backend(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    options: ApproveOptions,
    make_tracker: Callable[[], IssueTracker | None],
) -> None:
    """backend 승인·반려를 기록한다. 마감 관문 통과가 없으면 종료 3."""
    target = backend_target(project.root)
    if target is None:
        usage_error(report, "git 저장소가 아닙니다", "프로젝트 폴더에서 sf approve backend")
        return
    commit, tree = target
    gate = SqliteGateRepository(conn).latest_backend_gate(commit)
    if gate is None or gate[0] != "pass":
        message = f"커밋 {commit[:12]} 의 마감 관문 통과 기록이 없습니다 (BR-16)"
        usage_error(report, message, "sf gate backend")
        return
    notes, skipped = _read_review(project, gate[1], commit)
    ask = _warn_partial(report, skipped, options.ask)
    items = backend_checklist(n.item_text for n in notes)
    report.data = {
        "target": commit,
        "approver": options.approver,
        "gate_run": gate[1],
        "review": {area: sum(1 for n in notes if n.area == area) for area in ("보안", "SOLID")},
    }
    try:
        answers = [ask_item(n, len(items), text, ask) for n, text in
                   enumerate(items, start=1)]  # fmt: skip
        decision, comment = _decide(options)
        tracker = make_tracker()

        def open_issue(answer: CheckAnswer, moment: str) -> tuple[str, str]:
            task = followup_task(answer, stamp_of(moment))
            return open_followup_issue(SqliteIssueRepository(conn), tracker, project.name, task)

        request = BackendApproval(commit, tree, options.approver, decision, comment, answers)
        result = approve_backend(SqliteApprovalRepository(conn), request, open_issue,
                                 options.clock)  # fmt: skip
    except ReasonRequired as exc:
        usage_error(report, f"{exc} (BR-15)", "사유를 적어 다시 sf approve backend")
        return
    except EOFError:
        input_ended(report, "backend")
        return
    except PlanNotApproved:
        usage_error(report, "공장 DB 에 이 프로젝트가 없습니다", "sf check 후 sf plan")
        return
    if result.invalidated:
        report.items.append(Item("warn", "backend 가 바뀌어 이전 backend 승인이 무효가 되었습니다"))
    report.data.update(
        decision=decision,
        comment=comment,
        items=[{"item_no": a.item_no, "text": a.item_text, "result": a.result,
                "comment": a.comment, "issue": result.issues.get(a.item_no)} for a in answers],
    )  # fmt: skip
    issues = list(result.issues.values())
    if decision == "approved":
        report.next = (
            "sf run (화면 이슈)" if not issues else f"sf run 으로 {', '.join(issues)} 처리"
        )
    else:
        report.next = "고친 뒤 sf gate backend 후 sf approve backend"


def render_approve_backend(report: Report, verbose: bool = False) -> str:
    """WF-F07(backend): 대상 커밋·승인자, 자동 검사 요약, 항목별 답, [기록], 다음."""
    data = report.data
    lines = [header(report)]
    if "target" in data:
        review = data["review"]
        lines.append(f"대상 커밋 {data['target'][:12]} · 승인자 {data['approver']}")
        lines.append(
            f"자동 검사: 마감 관문 [통과] ({data['gate_run']}) · 검수 모델 의견 "
            f"{review['보안'] + review['SOLID']}건 (보안 {review['보안']}, SOLID {review['SOLID']})"
        )
    lines.append("")
    lines.extend(f"{LABELS[i.verdict]} {i.message}" for i in report.items)
    lines.extend(answer_lines(data))
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)


def answer_lines(data: dict[str, Any]) -> list[str]:
    """항목별 답 줄과 [기록] 줄 (backend·final 공통)."""
    lines = []
    for item in data.get("items", []):
        comment = f"  {item['comment']}" if item["comment"] else ""
        issue = f"  → 새 이슈 {item['issue']}" if item["issue"] else ""
        lines.append(f"{item['item_no']:>3}. {_RESULT_TEXT[item['result']]}{comment}{issue}")
    if "decision" in data:
        failed = [str(i["item_no"]) for i in data["items"] if i["result"] == "fail"]
        tail = f" · 실패 항목 {'·'.join(failed)} 은 새 이슈로 만들었습니다" if failed else ""
        lines.append(f"[기록] {_DECISION_TEXT[data['decision']]}{tail}")
    return lines
