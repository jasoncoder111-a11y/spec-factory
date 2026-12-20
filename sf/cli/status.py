"""sf status 기본 화면과 이슈 상세 (T-13, T-32, F-14, AC-05.4, AC-14.2, WF-F05, WF-F06).

GitHub 를 부르지 않고 공장 SQLite 만 읽는다. 종료 코드는 0, 없는 이슈 번호만 3.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from sf.adapters.store import SqliteIssueDetailRepository, SqliteIssueRepository
from sf.cli.check import DOCS_DIR
from sf.cli.output import LABELS, Report
from sf.cli.project import Project, usage_error
from sf.production.detail import (
    IssueDetail,
    IssueNotFound,
    detail_next_step,
    issue_detail,
    issue_label,
    issue_times,
)
from sf.production.domain import parse_plan_tasks
from sf.production.ports import AttemptTrace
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
STATE_LABELS = dict(STATE_COLUMNS)
ROLE_LABELS = {"test": "테스트", "implement": "구현"}
OUTCOME_LABELS = dict(zip(("pass", "fail", "aborted"), ("통과", "실패", "중단"), strict=True))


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


def run_issue_detail(report: Report, project: Project, conn: sqlite3.Connection, key: str) -> None:
    """sf status <번호>: 이슈 하나의 시도별 결과를 report.data["issue"] 에 넣는다 (AC-14.2)."""
    plan = project.root / DOCS_DIR / "8-plan.md"
    tasks = parse_plan_tasks(plan.read_text(encoding="utf-8")) if plan.is_file() else []
    try:
        detail = issue_detail(
            SqliteIssueDetailRepository(conn), project.name, key, {t.key: t for t in tasks}
        )
    except IssueNotFound as exc:
        usage_error(report, str(exc), "sf status")
        return
    report.data = {"issue": _issue_data(detail, project.root)}
    report.next = detail_next_step(detail.issue)


def run_times(report: Report, project: Project, conn: sqlite3.Connection) -> None:
    """sf status --time: 이슈별 에이전트·사람 시간 (T-22)."""
    report.data = {
        "times": [
            {
                "task_key": t.issue.task_key,
                "state": t.issue.state,
                "agent_attempts": t.agent_attempts,
                "agent_seconds": t.agent_seconds,
                "human_attempts": t.human_attempts,
                "human_seconds": t.human_seconds,
                "human_unrecorded": t.unrecorded,
            }
            for t in issue_times(SqliteIssueDetailRepository(conn), project.name)
        ]
    }
    report.next = "sf status"


def _human_text(row: dict[str, Any]) -> str:
    """시간을 적지 않은 사람 시도는 0분으로 보이지 않게 따로 적는다."""
    if not row["human_attempts"]:
        return "-"
    missing = f"기록 없음 {row['human_unrecorded']}회" if row["human_unrecorded"] else ""
    if row["human_unrecorded"] == row["human_attempts"]:
        return missing
    return f"{row['human_seconds'] / 60:.0f}분" + (f" ({missing})" if missing else "")


def _time_lines(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return ["시간 기록  없음"]
    table = [("작업", "상태", "에이전트 시도", "에이전트 시간", "사람 시도", "사람 시간")]
    for row in rows:
        state = STATE_LABELS.get(row["state"], row["state"])
        agent = f"{row['agent_seconds'] / 60:.0f}분"
        table.append((row["task_key"], state, str(row["agent_attempts"]), agent,
                      str(row["human_attempts"]), _human_text(row)))  # fmt: skip
    widths = [max(map(_width, column)) + 2 for column in zip(*table, strict=True)]
    return [
        "".join(c + " " * (w - _width(c)) for c, w in zip(cells, widths, strict=True)).rstrip()
        for cells in table
    ]


def _attempt_data(attempt: AttemptTrace) -> dict[str, Any]:
    folder = str(Path(attempt.prompt_path).parent) if attempt.prompt_path else None
    return {
        "seq": attempt.seq,
        "role": attempt.role,
        "author": attempt.author,
        "outcome": attempt.outcome,
        "failed": [
            {"check_no": f.check_no, "name": f.name, "metric": f.metric} for f in attempt.failed
        ],
        "folder": folder,
    }


def _issue_data(detail: IssueDetail, root: Path) -> dict[str, Any]:
    issue = detail.issue
    attempts = [_attempt_data(a) for a in detail.attempts]
    return {
        "number": issue.github_number,
        "task_key": issue.task_key,
        "label": issue_label(issue),
        "title": issue.title,
        "area": issue.area,
        "state": issue.state,
        "branch": issue.branch,
        "related": list(detail.related),
        "blocked": list(detail.blocked),
        "attempts": attempts,
        "detail": _folder_line(attempts[-1]["folder"], root) if attempts else None,
    }


def _folder_line(folder: str | None, root: Path) -> str | None:
    """마지막 시도 폴더(프로젝트 기준 경로)와 그 안의 파일 이름들."""
    if folder is None:
        return None
    path = Path(folder)
    shown = path.relative_to(root) if path.is_relative_to(root) else path
    names = sorted(p.name for p in path.iterdir() if p.is_file()) if path.is_dir() else []
    return f"{shown.as_posix()}/" + (f" ({', '.join(names)})" if names else "")


def _failed_text(attempt: dict[str, Any]) -> str:
    parts = [f"{f['name']}: {f['metric']}" if f["metric"] else f["name"] for f in attempt["failed"]]
    return ", ".join(parts) or "-"


def _detail_lines(issue: dict[str, Any]) -> list[str]:
    """WF-F06 화면 본문."""
    head = [f"#{issue['label']}", f"[{issue['area'].upper()}]", issue["title"]]
    tail = [STATE_LABELS.get(issue["state"], issue["state"])] + (
        [issue["branch"]] if issue["branch"] else []
    )
    lines = [" ".join(head) + " · " + " · ".join(tail)]
    lines.append("관련: " + (", ".join(issue["related"]) or "없음"))
    lines.append("")
    if not issue["attempts"]:
        lines.append("시도  없음")
    else:
        lines.append("시도  역할   결과   실패 검사")
        for a in issue["attempts"]:
            role = ROLE_LABELS.get(a["role"], a["role"])
            outcome = OUTCOME_LABELS.get(a["outcome"], "진행 중")
            lines.append(f"{a['seq']:<6}{role:<5}{outcome:<5}{_failed_text(a)}")
    if issue["detail"]:
        lines.extend(["", f"자세히: {issue['detail']}"])
    if issue["blocked"]:
        lines.append("멈춘 이슈: " + ", ".join(f"#{b}" for b in issue["blocked"]))
    return lines


def render_status(report: Report, verbose: bool = False) -> str:
    """WF-F05·WF-F06 화면. 실패가 있으면(예: DB 버전 불일치, 없는 이슈) 판정 줄도 보인다."""
    lines = [f"sf {report.command} · {report.project} · {report.run_id}", ""]
    lines.extend(f"{LABELS[item.verdict]} {item.message}" for item in report.items)
    if "documents" in report.data:
        lines.append(_documents_line(report.data["documents"]))
        lines.append("")
        lines.extend(_issue_lines(report.data["issues"]))
    if "times" in report.data:
        lines.extend(_time_lines(report.data["times"]))
    if "issue" in report.data:
        lines.extend(_detail_lines(report.data["issue"]))
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)
