"""sf evidence (--import 없이): 증거 묶음 만들기와 출력 (T-29, F-10, 7-cli-spec §5·§6)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from sf.adapters.evidence_store import SqliteEvidenceRepository
from sf.adapters.git import GitWorkspace
from sf.cli.output import Item, Report
from sf.cli.project import RUNS_DIR, Project
from sf.release.evidence import PACK_DIR, SUMMARY, PackOutcome, PackPorts, PackRequest, make_pack
from sf.release.ports import ReleaseTests
from sf.release.trace import Trace
from sf.spec.domain import parse_document


def _item_keys(name: str, text: str) -> list[str]:
    return [item.key for item in parse_document(name, text).items]


def _trace_data(trace: Trace) -> dict[str, int]:
    return {"fr": trace.requirements, "reached": trace.requirements - len(trace.unreached)}


def _report_pack(report: Report, outcome: PackOutcome) -> None:
    release, trace = outcome.release, outcome.trace
    assert release is not None and trace is not None and outcome.path is not None
    place = f"{PACK_DIR}/{outcome.path.name}"
    counts = _trace_data(trace)
    passed = sum(1 for t in trace.tests if t.verdict == "pass")
    report.items += [
        Item("pass", f"릴리스 {release.version} · 커밋 {release.commit[:7]} · 묶음 해시 일치",
             rule="BR-19"),
        Item("pass", f"추적 — FR {counts['fr']}개 모두 통과한 시험에 닿음 · 시험 {passed}개 통과",
             rule="AC-10.1"),
    ]  # fmt: skip
    if trace.untested_rules:
        rules = tuple(f"{i.key} {i.title}" for i in trace.untested_rules)
        report.items.append(Item("warn", f"통과한 시험이 없는 업무 규칙 {len(rules)}개", rules))
    detail = (
        f"SHA256SUMS {outcome.sha256}",
        f"사람 작성 커밋 {outcome.human_commits}개 · 이전 릴리스 {outcome.previous or '없음'}",
    )
    report.items.append(Item("pass", f"증거 묶음 {place} · 파일 {outcome.files}개", detail))
    report.next = f"{place}/{SUMMARY} 을 검토하고 {PACK_DIR}/ 를 커밋"
    report.data.update(pack_path=str(outcome.path), sha256=outcome.sha256,
                       diff_from=outcome.previous)  # fmt: skip


def run_evidence_pack(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    previous: str | None,
    tools: tuple[Callable[[Path], ReleaseTests], Callable[[], datetime]],
) -> None:
    """tools 는 (시험 실행기 조립 함수, 시계). 0 만듦, 1 불일치·실패·끊김, 3 선행 조건."""
    make_tests, clock = tools
    ports = PackPorts(SqliteEvidenceRepository(conn), GitWorkspace(project.root),
                      make_tests(project.root), _item_keys)  # fmt: skip
    request = PackRequest(project.name, project.root, project.root / RUNS_DIR, report.run_id,
                          previous, Path.home())  # fmt: skip
    outcome = make_pack(ports, request, clock)
    report.exit_code = outcome.exit_code
    if outcome.trace is not None:
        report.data["trace"] = _trace_data(outcome.trace)
    if outcome.message:
        report.items.append(Item("fail", outcome.message, outcome.detail))
        report.next = outcome.next_step
        return
    _report_pack(report, outcome)
