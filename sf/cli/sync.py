"""sf sync: 공장 DB 기준으로 GitHub 이슈 맞추기 조립과 출력 (T-13, F-05, AC-05.4·05.5)."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from sf.adapters.store import SqliteIssueRepository
from sf.cli.output import Item, Report
from sf.cli.plan import PLAN_FILE
from sf.cli.project import Project
from sf.production.ports import IssueTracker, TrackerUnavailable
from sf.production.services import SyncResult, sync_issues

EXIT_FAIL = 1
EXIT_USAGE = 3


def run_sync(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    tracker: IssueTracker,
    now: datetime,
) -> None:
    """GitHub 와 맞추고 결과를 report 에 채운다. 충돌·연결 실패는 종료 코드 1."""
    path = project.root / PLAN_FILE
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        result = sync_issues(SqliteIssueRepository(conn), tracker, project.name, now, text)
    except TrackerUnavailable as exc:
        report.items.append(Item("fail", f"GitHub 연결 실패 — {exc}"))
        report.next = "GitHub 연결을 확인한 뒤 sf sync"
        report.exit_code = EXIT_USAGE
        return
    _report(report, result)


def _report(report: Report, result: SyncResult) -> None:
    report.data = {
        "created": result.created,
        "closed": result.closed,
        "conflicts": list(result.conflicts),
    }
    report.items.append(
        Item("pass", f"GitHub 맞추기 — 이슈 생성 {result.created}건 · 닫음 {result.closed}건")
    )
    for key in result.conflicts:
        report.items.append(
            Item("fail", f"{key} 충돌 — GitHub 에서는 닫혔지만 공장 DB 는 완료가 아님")
        )
    if result.conflicts:
        report.exit_code = EXIT_FAIL
        report.next = f"충돌한 작업을 확인({', '.join(result.conflicts)}) 뒤 sf sync"
    else:
        report.next = "sf status"
