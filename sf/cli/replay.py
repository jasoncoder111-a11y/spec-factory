"""sf replay: 재현 실행 조립과 출력 (T-32, F-11, AC-11.1~11.2, SC-07.E1, 7-cli-spec §5·§6)."""

from __future__ import annotations

import platform
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sf.adapters.git import GitWorkspace
from sf.adapters.replay_store import SqliteReplayRepository
from sf.cli.output import Item, Report
from sf.cli.project import RUNS_DIR, Project
from sf.release.ports import GateCheckRow, ReplayGates
from sf.release.replay import (
    Comparison,
    Delivery,
    ReplayOutcome,
    ReplayPorts,
    ReplayRequest,
    replay_release,
)

GATES = ("issue", "backend", "e2e", "build")
RECORD_DIR = "replay"
_VERDICT_TEXT = {"pass": "통과", "fail": "실패", "warn": "주의"}


@dataclass(frozen=True)
class ReplayOptions:
    """sf replay 인자: 릴리스 버전, --gate, 관문 조립 함수, 시계."""

    version: str
    gate: str | None
    make_gates: Callable[[Project], ReplayGates]
    clock: Callable[[], datetime]


def _relative(project: Project, path: Path) -> str:
    try:
        return path.resolve().relative_to(project.root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _delivery_item(project: Project, delivery: Delivery) -> Item:
    known = "공장 DB 의 해시와 같음"
    if not delivery.known:
        known = "공장 DB 에 이 증거 묶음의 기록이 없어 묶음 안의 해시 목록으로만 확인함"
    message = (f"납품 기록 {delivery.version} · 커밋 {delivery.commit[:7]} · "
               f"{_relative(project, delivery.folder)}")  # fmt: skip
    return Item("pass", message, (f"SHA256SUMS {delivery.sha256}", known))


def _measured(check: GateCheckRow) -> str:
    return f"{check.tool} {check.tool_version} · {check.metric or '-'}"


def _difference(project: Project, c: Comparison, now: GateCheckRow) -> Item:
    before = c.delivered
    message = (f"{c.gate} {before.no} {before.name} — 납품 당시 {_VERDICT_TEXT[before.verdict]}, "
               f"지금 {_VERDICT_TEXT[now.verdict]}")  # fmt: skip
    detail = (f"납품 당시: {_measured(before)}", f"지금: {_measured(now)}",
              f"출력: {_relative(project, Path(now.output_path))}")  # fmt: skip
    return Item("fail", message, detail, rule="AC-11.2")


def _gate_items(project: Project, gate: str, comparisons: list[Comparison]) -> list[Item]:
    """차이가 있으면 검사마다 한 줄, 없으면 관문 한 줄. 돌리지 못한 검사는 따로 알린다."""
    replayed = [c for c in comparisons if c.replayed is not None]
    items = [_difference(project, c, c.replayed) for c in replayed
             if c.replayed is not None and not c.same]  # fmt: skip
    if not items:
        message = f"{gate} — 검사 {len(replayed)}개의 판정이 납품 당시와 같음"
        items.append(Item("pass", message, rule="AC-11.1"))
    return items + [
        Item("warn", f"{gate} {c.delivered.no} {c.delivered.name} — 다시 돌리지 않음 "
             "(Windows 빌드 PC 의 build.ps1 만 돌린다)")
        for c in comparisons if c.replayed is None
    ]  # fmt: skip


def _facts(check: GateCheckRow) -> dict[str, Any]:
    return {"verdict": check.verdict, "tool": check.tool, "tool_version": check.tool_version,
            "metric": check.metric}  # fmt: skip


def _check_data(project: Project, c: Comparison) -> dict[str, Any]:
    now = c.replayed
    replayed = now and {**_facts(now), "output": _relative(project, Path(now.output_path))}
    return {"gate": c.gate, "check_no": c.delivered.no, "name": c.delivered.name, "same": c.same,
            "delivered": _facts(c.delivered), "replayed": replayed}  # fmt: skip


def _report_outcome(report: Report, project: Project, outcome: ReplayOutcome) -> None:
    delivery, comparisons = outcome.delivery, outcome.comparisons
    assert delivery is not None
    report.items.append(_delivery_item(project, delivery))
    for gate in dict.fromkeys(c.gate for c in comparisons):
        report.items += _gate_items(project, gate, [c for c in comparisons if c.gate == gate])
    if outcome.exit_code:
        report.next = f"차이의 까닭을 출력에서 확인한 뒤 sf replay {delivery.version}"
    report.data.update(
        version=delivery.version, commit=delivery.commit, pack=_relative(project, delivery.folder),
        same=outcome.exit_code == 0, checks=[_check_data(project, c) for c in comparisons],
    )  # fmt: skip


def run_replay(
    report: Report, project: Project, conn: sqlite3.Connection, options: ReplayOptions
) -> None:
    """0 판정이 모두 같음, 1 차이 있음·납품 기록이 바뀜, 3 견줄 기록·커밋·가상환경 없음."""
    ports = ReplayPorts(SqliteReplayRepository(conn), GitWorkspace(project.root),
                        options.make_gates(project))  # fmt: skip
    request = ReplayRequest(
        project.name, project.root, options.version, options.gate, report.run_id,
        platform.node() or "unknown", project.root / RUNS_DIR / report.run_id / RECORD_DIR,
    )  # fmt: skip
    outcome = replay_release(ports, request, options.clock)
    report.exit_code = outcome.exit_code
    if outcome.message:
        report.items.append(Item("fail", outcome.message, outcome.detail))
        report.next = outcome.next_step
        return
    _report_outcome(report, project, outcome)
