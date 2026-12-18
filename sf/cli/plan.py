"""sf plan: 승인된 실행계획 → 이슈 조립과 출력 (T-13, F-05, AC-05.1~05.4, BR-05).

T-33: --from-impact <ID> 는 영향 범위 후보 작업만 이슈로 만든다 (F-18, AC-18.2·18.3).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from sf.adapters.store import SqliteIssueRepository, SqliteSpecRepository
from sf.cli.output import Item, Report
from sf.cli.project import Project, usage_error
from sf.production.domain import PlanNotApproved, SpecCheckNotPassed
from sf.production.ports import IssueTracker
from sf.production.services import PlanResult, plan_from_impact, plan_issues
from sf.spec.domain import UnknownSpecItem
from sf.spec.services import impact_of

PLAN_FILE = "docs/8-plan.md"


def _plan_text(report: Report, project: Project) -> str | None:
    path = project.root / PLAN_FILE
    if not path.is_file():
        usage_error(report, f"실행계획이 없습니다: {PLAN_FILE}", "sf draft plan")
        return None
    return path.read_text(encoding="utf-8")


def _guarded(report: Report, call: Callable[[], PlanResult]) -> PlanResult | None:
    """앞 단계 미완(실행계획 미승인·점검 미통과, BR-05)은 종료 코드 3."""
    try:
        return call()
    except PlanNotApproved as exc:
        usage_error(report, f"{exc} ({PLAN_FILE})", "sf approve plan")
    except SpecCheckNotPassed as exc:
        usage_error(report, f"{exc} ({exc.br_id})", "sf check")
    return None


def run_plan(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    tracker: IssueTracker | None,
    dry_run: bool,
) -> None:
    """실행계획을 읽어 이슈를 만들고 결과를 report 에 채운다. 앞 단계 미완은 종료 코드 3."""
    text = _plan_text(report, project)
    if text is None:
        return
    repo = SqliteIssueRepository(conn)
    result = _guarded(report, lambda: plan_issues(repo, tracker, project.name, text, dry_run))
    if result is not None:
        _report(report, result, dry_run, offline=tracker is None)


def run_plan_from_impact(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    tracker: IssueTracker | None,
    item_key: str,
) -> None:
    """영향 범위의 다시 할 작업 후보만 이슈로 만든다. 없는 ID 는 종료 코드 3."""
    text = _plan_text(report, project)
    if text is None:
        return
    try:
        tasks = impact_of(SqliteSpecRepository(conn), project.name, item_key).tasks
    except UnknownSpecItem as exc:
        usage_error(report, str(exc), "명세 항목 ID 를 확인한 뒤 sf impact <ID>")
        return
    repo = SqliteIssueRepository(conn)
    result = _guarded(report, lambda: plan_from_impact(repo, tracker, project.name, text, tasks))
    if result is not None:
        _report(report, result, dry_run=False, offline=tracker is None)
        report.data["from_impact"] = item_key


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
