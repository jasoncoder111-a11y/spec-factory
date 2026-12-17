"""sf impact: 명세 항목 하나의 영향 범위 조립과 출력 (T-33, F-18, AC-18.1·18.2, WF-F10).

공장 DB 를 읽기만 한다. 후보는 sf plan --from-impact 로 이슈가 된다.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from sf.adapters.store import SqliteSpecRepository
from sf.cli.output import LABELS, Item, Report
from sf.cli.project import Project, usage_error
from sf.spec.domain import UnknownSpecItem
from sf.spec.services import impact_of

SEPARATOR = " · "
NONE = "없음"


def run_impact(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    item_key: str,
    depth: int | None,
) -> None:
    """영향 범위를 모아 report 에 채운다. 없는 ID 는 종료 코드 3."""
    try:
        impact = impact_of(SqliteSpecRepository(conn), project.name, item_key, depth)
    except UnknownSpecItem as exc:
        usage_error(report, str(exc), "명세 항목 ID 를 확인한 뒤 sf impact <ID>")
        return
    report.data = {
        "item": impact.item_key,
        "title": impact.title,
        "items": [{"key": key, "kind": kind} for key, kind in impact.items],
        "code": impact.code,
        "tests": impact.tests,
        "tasks": impact.tasks,
    }
    report.items.append(
        Item("pass", f"영향 항목 {len(impact.items)}개 · 다시 할 작업 후보 {len(impact.tasks)}개")
    )
    if impact.tasks:
        report.next = f"관련 문서를 승인한 뒤 sf plan --from-impact {impact.item_key}"


def _joined(values: list[str]) -> str:
    return SEPARATOR.join(values) or NONE


def _impact_lines(data: dict[str, Any]) -> list[str]:
    """run_impact 가 채운 data 로 WF-F10 본문을 만든다."""
    tasks: list[str] = data["tasks"]
    lines = [
        f"{data['item']} {data['title']} — 영향 범위 (추적 링크 기준)",
        "",
        f"명세    {_joined([item['key'] for item in data['items']])}",
        f"코드    {_joined(data['code'])}",
        f"테스트  {_joined(data['tests'])}",
        "",
        f"다시 할 작업 후보 {len(tasks)}개 (나머지 이슈는 영향 없음)",
    ]
    lines.extend(f" {n}. {key}" for n, key in enumerate(tasks, start=1))
    return lines


def render_impact(report: Report, verbose: bool = False) -> str:
    """WF-F10 화면. 없는 ID 처럼 실패면 판정 줄만 보인다."""
    lines = [f"sf {report.command} · {report.project} · {report.run_id}", ""]
    if "item" in report.data:
        lines.extend(_impact_lines(report.data))
    else:
        lines.extend(f"{LABELS[item.verdict]} {item.message}" for item in report.items)
    lines.extend(["", f"다음: {report.next or NONE}"])
    return "\n".join(lines)
