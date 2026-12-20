"""sf sync: 공장 DB 기준으로 GitHub 이슈 맞추기 조립과 출력 (T-13, F-05, AC-05.4·05.5)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime

from sf.adapters.store import SqliteIssueRepository
from sf.approval.ports import ChangeHistory
from sf.cli.approve_backend import REAPPROVE, check_backend_approval
from sf.cli.output import Item, Report
from sf.cli.plan import PLAN_FILE
from sf.cli.project import Project
from sf.production.ports import IssueTracker, TrackerUnavailable
from sf.production.services import SyncResult, mark_merged, sync_issues

EXIT_FAIL = 1
EXIT_USAGE = 3


@dataclass(frozen=True)
class SyncLinks:
    """sf sync 가 보는 바깥: GitHub(원격 없는 프로젝트는 None), 브랜치 병합 여부, 커밋 기록."""

    tracker: IssueTracker | None
    merged: Callable[[str], bool] | None = None
    history: ChangeHistory | None = None


def run_sync(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    links: SyncLinks,
    now: datetime,
) -> None:
    """병합된 브랜치를 완료로 바꾸고 GitHub 와 맞춘다. 충돌·연결 실패는 종료 코드 1.

    tracker 가 None 이면(원격 없는 프로젝트) GitHub 단계 없이 병합만 반영한다.
    """
    path = project.root / PLAN_FILE
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    repo = SqliteIssueRepository(conn)
    tracker = links.tracker
    done = mark_merged(repo, project.name, links.merged) if links.merged else []
    invalidated = links.history is not None and check_backend_approval(
        report, conn, links.history, lambda: now
    )
    try:
        result = replace(sync_issues(repo, tracker, project.name, now, text), merged=done)
    except TrackerUnavailable as exc:
        report.items.append(Item("fail", f"GitHub 연결 실패 — {exc}"))
        report.next = "GitHub 연결을 확인한 뒤 sf sync"
        report.exit_code = EXIT_USAGE
        return
    _report(report, result, tracker is not None)
    if invalidated and not result.conflicts:
        report.next = REAPPROVE


def _report(report: Report, result: SyncResult, tracker_used: bool = True) -> None:
    report.data.update(
        created=result.created,
        closed=result.closed,
        conflicts=list(result.conflicts),
        merged=list(result.merged),
    )
    if result.merged:
        report.items.append(Item("pass", f"병합 반영 — 완료 {', '.join(result.merged)}"))
    if tracker_used:
        report.items.append(
            Item("pass", f"GitHub 맞추기 — 이슈 생성 {result.created}건 · 닫음 {result.closed}건")
        )
    else:
        report.items.append(Item("pass", "로컬 프로젝트 — GitHub 단계 없음 (원격 없음)"))
    for key in result.conflicts:
        report.items.append(
            Item("fail", f"{key} 충돌 — GitHub 에서는 닫혔지만 공장 DB 는 완료가 아님")
        )
    if result.conflicts:
        report.exit_code = EXIT_FAIL
        report.next = f"충돌한 작업을 확인({', '.join(result.conflicts)}) 뒤 sf sync"
    else:
        report.next = "sf status"
