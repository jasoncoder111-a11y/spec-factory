"""sf plan: 승인된 실행계획 → 이슈 조립과 출력 (T-13, F-05, AC-05.1~05.4, BR-05)."""

from __future__ import annotations

import sqlite3

from sf.adapters.store import SqliteIssueRepository
from sf.cli.output import Item, Report
from sf.cli.project import Project, usage_error
from sf.production.domain import PlanNotApproved, SpecCheckNotPassed
from sf.production.ports import IssueTracker
from sf.production.services import PlanResult, plan_issues

PLAN_FILE = "docs/8-plan.md"


def run_plan(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    tracker: IssueTracker | None,
    dry_run: bool,
) -> None:
    """실행계획을 읽어 이슈를 만들고 결과를 report 에 채운다. 앞 단계 미완은 종료 코드 3."""
    path = project.root / PLAN_FILE
    if not path.is_file():
        usage_error(report, f"실행계획이 없습니다: {PLAN_FILE}", "sf draft plan")
        return
    text = path.read_text(encoding="utf-8")
    try:
        result = plan_issues(SqliteIssueRepository(conn), tracker, project.name, text, dry_run)
    except PlanNotApproved as exc:
        usage_error(report, f"{exc} ({PLAN_FILE})", "sf approve plan")
        return
    except SpecCheckNotPassed as exc:
        usage_error(report, f"{exc} ({exc.br_id})", "sf check")
        return
    _report(report, result, dry_run, offline=tracker is None)


def _report(report: Report, result: PlanResult, dry_run: bool, offline: bool) -> None:
    report.data = {
        "created": result.created,
        "skipped": result.skipped,
        "local_only": result.local_only,
        "planned": list(result.planned),
    }
    if dry_run:
        report.items.append(
            Item(
                "pass",
                f"만들 이슈 {result.created}건 · 건너뜀 {result.skipped}건 (--dry-run)",
                result.planned,
            )
        )
        report.next = "sf plan" if result.planned else "sf run"
        return
    if offline:
        message = f"로컬 기록 {result.local_only}건 · 건너뜀 {result.skipped}건 (--no-github)"
        report.items.append(Item("pass", message))
    else:
        message = f"이슈 {result.created}건 생성 · 건너뜀 {result.skipped}건"
        report.items.append(Item("pass", message))
        if result.local_only:
            report.items.append(
                Item("warn", f"GitHub 연결 실패 — 로컬 기록만 {result.local_only}건 만들었습니다")
            )
    report.next = "연결되면 sf sync" if result.local_only else "sf run"
