"""sf status 기본 화면: 문서 상태와 영역별 이슈 상태 (T-13, F-14, AC-05.4, WF-F05).

GitHub 를 부르지 않고 공장 SQLite 만 읽는다. 종료 코드는 항상 0.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from typing import Any

from sf.adapters.store import SqliteIssueRepository
from sf.cli.output import LABELS, Report
from sf.cli.project import Project
from sf.production.services import StatusSummary, status_summary

DOCUMENT_ORDER = (
    "domain", "prd", "scenario", "wireframe", "architecture", "erd", "swagger", "plan",
)  # fmt: skip
DOCUMENT_MARKS = {"approved": "✓", "needs_recheck": "!"}
STATE_COLUMNS = (
    ("waiting", "대기"),
    ("ready", "준비"),
    ("in_progress", "진행 중"),
    ("review", "검토 대기"),
    ("done", "완료"),
    ("needs_human", "사람 필요"),
)
AREA_ORDER = ("db", "be", "fe", "pkg", "qa")
FIRST_COLUMN = 6


def run_status(report: Report, project: Project, conn: sqlite3.Connection) -> None:
    """공장 DB 에서 진행 현황을 모아 report.data 에 넣는다 (7-cli-spec §6 status data)."""
    summary = status_summary(SqliteIssueRepository(conn), project.name)
    total = sum(sum(states.values()) for states in summary.issues.values())
    done = sum(states.get("done", 0) for states in summary.issues.values())
    report.data = {
        "plan": {"done": done, "total": total},
        "documents": summary.documents,
        "issues": summary.issues,
    }
    report.next = _next_step(summary, done, total)


def _next_step(summary: StatusSummary, done: int, total: int) -> str:
    if total == 0:
        return "sf plan"
    needs_human = sum(states.get("needs_human", 0) for states in summary.issues.values())
    if needs_human:
        return f"사람 필요 {needs_human}건 확인"
    return "sf run" if done < total else "없음"


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _documents_line(documents: dict[str, Any]) -> str:
    marks = [
        f"{n} {DOCUMENT_MARKS.get(str(documents[kind]), '-')}"
        for n, kind in enumerate(DOCUMENT_ORDER, start=1)
        if kind in documents
    ]
    if not marks:
        return "문서  없음"
    approved = all(documents.get(kind) == "approved" for kind in DOCUMENT_ORDER)
    return "문서  " + "  ".join(marks) + ("  (모두 승인)" if approved else "")


def _issue_lines(issues: dict[str, dict[str, int]]) -> list[str]:
    if not issues:
        return ["이슈  없음"]
    widths = [_width(label) + 2 for _, label in STATE_COLUMNS]
    header = "이슈".ljust(FIRST_COLUMN - 2) + "".join(
        " " * (w - _width(label)) + label
        for w, (_, label) in zip(widths, STATE_COLUMNS, strict=True)
    )
    lines = [header]
    for area in sorted(issues, key=lambda a: AREA_ORDER.index(a) if a in AREA_ORDER else 99):
        counts = issues[area]
        cells = "".join(
            str(counts.get(state, 0)).rjust(w)
            for w, (state, _) in zip(widths, STATE_COLUMNS, strict=True)
        )
        lines.append(area.upper().ljust(FIRST_COLUMN) + cells)
    return lines


def render_status(report: Report, verbose: bool = False) -> str:
    """WF-F05 화면. 실패가 있으면(예: DB 버전 불일치) 판정 줄도 보인다."""
    lines = [f"sf {report.command} · {report.project} · {report.run_id}", ""]
    lines.extend(f"{LABELS[item.verdict]} {item.message}" for item in report.items)
    if "documents" in report.data:
        lines.append(_documents_line(report.data["documents"]))
        lines.append("")
        lines.extend(_issue_lines(report.data["issues"]))
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)
