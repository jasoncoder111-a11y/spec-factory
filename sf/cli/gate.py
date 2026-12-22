"""sf gate backend·e2e: 관문 조립과 출력 (T-19·T-23, F-07, F-09, F-13, AC-09.7, 7-cli-spec §4).

검사 1·5·7·8·10·12·14 를 돌리고, 검토 모델(sf.toml [models] review)의 SOLID·OWASP 의견은 판정에
넣지 않고 backend 수동 확인 목록 후보로 남긴다. 통과하면 docs/frontend-integration.md 를 만든다.
"""

from __future__ import annotations

import platform
import sqlite3
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from sf.adapters.store import SqliteGateRepository
from sf.cli.output import LABELS, Item, Report, header, render_text
from sf.cli.project import RUNS_DIR, Project
from sf.cli.review import ReviewModelConfig, review_config
from sf.gate.backend import EXIT_LICENSE_UNKNOWN
from sf.gate.e2e import CHECK_NET
from sf.gate.ports import BackendProject, E2EProject, Reviewer
from sf.gate.services import (
    BackendGateOutcome,
    BackendGatePorts,
    BackendGateRequest,
    E2EGateOutcome,
    E2EGatePorts,
    E2EGateRequest,
    run_backend_gate,
    run_e2e_gate,
)

BACKEND_OUT = "backend"


@dataclass(frozen=True)
class GateOptions:
    """sf gate backend 인자: --skip-review, 프로젝트·검토 모델 조립 함수, 시계."""

    skip_review: bool
    make_project: Callable[[Project], BackendProject]
    make_reviewer: Callable[[ReviewModelConfig], Reviewer]
    clock: Callable[[], datetime]


def _relative(project: Project, path: str) -> str:
    target = Path(path)
    try:
        return target.resolve().relative_to(project.root.resolve()).as_posix()
    except ValueError:
        return path


def _check_items(project: Project, outcome: BackendGateOutcome) -> list[Item]:
    items = []
    for c in outcome.result.checks:
        metric = f" — {c.metric}" if c.metric else ""
        detail = () if c.verdict == "pass" else (f"출력: {_relative(project, c.output_path)}",)
        items.append(Item(c.verdict, f"{c.check_no} {c.name}{metric}", detail,
                          rule=f"검사 {c.check_no}"))  # fmt: skip
    return items


def _review_items(project: Project, outcome: BackendGateOutcome) -> list[Item]:
    if outcome.review_error is not None:
        return [Item("warn", f"검토 의견 없음 — 검토 모델 연결 실패: {outcome.review_error}")]
    if outcome.review_path is None:
        return []
    where = _relative(project, outcome.review_path)
    reasons: dict[str, list[str]] = {}
    for skipped in outcome.review_skipped:
        reasons.setdefault(skipped.reason, []).append(skipped.path)
    count = len(outcome.review_skipped)
    partial = f" — 일부만 검토함, 검토하지 않은 파일 {count}개" if count else ""
    missed = [f"검토하지 않음({why}): {', '.join(paths)}" for why, paths in reasons.items()]
    message = f"검토 의견 {len(outcome.notes)}건{partial} (판정 아님, backend 확인 목록으로)"
    return [Item("warn", message, (*missed, f"기록: {where}"))]


def _next(outcome: BackendGateOutcome) -> str:
    if outcome.verdict == "pass":
        return "sf approve backend"
    if outcome.exit_code == EXIT_LICENSE_UNKNOWN:
        return "license-allowlist.toml 에 라이선스 판정을 적은 뒤 sf gate backend"
    return "실패 출력을 보고 이슈로 고친 뒤 sf gate backend"


def run_gate_backend(
    report: Report, project: Project, conn: sqlite3.Connection, options: GateOptions
) -> None:
    """마감 관문을 돌리고 결과를 report 에 넣는다. 종료 코드 0 통과, 1 실패, 2 라이선스 불명."""
    reviewer = None
    if not options.skip_review:
        reviewer = options.make_reviewer(review_config(project, None)[1])
    ports = BackendGatePorts(SqliteGateRepository(conn), options.make_project(project), reviewer)
    out_dir = project.root / RUNS_DIR / report.run_id / BACKEND_OUT
    request = BackendGateRequest(project.name, report.run_id, platform.node() or "unknown",
                                 out_dir)  # fmt: skip
    outcome = run_backend_gate(ports, request, options.clock)
    report.items.extend(_check_items(project, outcome))
    report.items.extend(_review_items(project, outcome))
    report.exit_code = outcome.exit_code
    report.next = _next(outcome)
    report.data.update(
        {
            "commit": outcome.commit,
            "checks": [
                {
                    "check_no": c.check_no,
                    "tool": c.tool,
                    "tool_version": c.tool_version,
                    "verdict": c.verdict,
                    "metric": c.metric,
                    "output_path": _relative(project, c.output_path),
                }
                for c in outcome.result.checks
            ],  # fmt: skip
            "guide_path": outcome.guide_path,
            "review": {
                "notes": [n.item_text for n in outcome.notes],
                "path": outcome.review_path and _relative(project, outcome.review_path),
                "error": outcome.review_error,
                "skipped": [asdict(s) for s in outcome.review_skipped],
            },
        }
    )
    if outcome.guide_path:
        report.items.append(Item("pass", f"통합 가이드를 만들었습니다: {outcome.guide_path}"))


def render_gate(report: Report, verbose: bool = False) -> str:
    """검사별 판정 줄, 실패 출력 위치, 검토 의견 수, 다음."""
    commit = str(report.data.get("commit", ""))[:12]
    lines = [header(report), f"대상 커밋: {commit}", ""]
    for item in report.items:
        lines.append(f"{LABELS[item.verdict]} {item.message}")
        lines.extend(f"       {d}" for d in item.detail)
    failed = sum(1 for i in report.items if i.rule and i.verdict == "fail")
    total = sum(1 for i in report.items if i.rule)
    lines += ["", f"검사 {total}개 중 실패 {failed}개", f"다음: {report.next or '없음'}"]
    return "\n".join(lines)


# ---------------------------------------------------------------- T-23 sf gate e2e

E2E_OUT = "e2e"
MAX_BLOCKED_SHOWN = 5


def _e2e_check_items(project: Project, outcome: E2EGateOutcome) -> list[Item]:
    items = []
    for c in outcome.checks:
        detail: list[str] = []
        if c.check_no == CHECK_NET:
            detail += outcome.blocked[:MAX_BLOCKED_SHOWN]
            if len(outcome.blocked) > MAX_BLOCKED_SHOWN:
                detail.append(f"{len(outcome.blocked) - MAX_BLOCKED_SHOWN}건 더 (출력 파일 참고)")
        else:
            detail += [f"{s.id}: {'테스트 없음' if s.verdict == 'missing' else '실패'}"
                       f"{' (' + ', '.join(s.files) + ')' if s.files else ''}"
                       for s in outcome.scenarios if s.verdict != "pass"]  # fmt: skip
        if c.verdict != "pass":
            detail.append(f"출력: {_relative(project, c.output_path)}")
        items.append(Item(c.verdict, f"{c.check_no} {c.name} — {c.metric}", tuple(detail),
                          rule=f"검사 {c.check_no}"))  # fmt: skip
    return items


def _e2e_data(project: Project, outcome: E2EGateOutcome) -> dict[str, object]:
    return {
        "commit": outcome.commit,
        "checks": [
            {
                "check_no": c.check_no,
                "name": c.name,
                "tool": c.tool,
                "tool_version": c.tool_version,
                "verdict": c.verdict,
                "metric": c.metric,
                "output": _relative(project, c.output_path),
            }
            for c in outcome.checks
        ],  # fmt: skip
        "scenarios": [
            {"id": s.id, "files": list(s.files), "verdict": s.verdict} for s in outcome.scenarios
        ],
        "screenshots": list(outcome.screenshots),
        "blocked": list(outcome.blocked),
    }


def run_gate_e2e(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    make_project: Callable[[Project], E2EProject],
    clock: Callable[[], datetime],
) -> None:
    """E2E 관문을 돌리고 결과를 report 에 넣는다. 0 통과, 1 실패, 3 선행 조건 미충족 (T-23)."""
    ports = E2EGatePorts(SqliteGateRepository(conn), make_project(project))
    out_dir = project.root / RUNS_DIR / report.run_id / E2E_OUT
    request = E2EGateRequest(project.name, report.run_id, platform.node() or "unknown", out_dir)
    outcome = run_e2e_gate(ports, request, clock)
    report.exit_code = outcome.exit_code
    if outcome.problems:
        report.items.extend(Item("fail", p) for p in outcome.problems)
        report.next = "선행 조건을 갖춘 뒤 sf gate e2e"
        return
    report.items.extend(_e2e_check_items(project, outcome))
    if outcome.screenshots:
        where = (RUNS_DIR / report.run_id / E2E_OUT / "screenshots").as_posix()
        report.items.append(Item("pass", f"스크린샷 {len(outcome.screenshots)}장 보관: {where}"))
    report.data.update(_e2e_data(project, outcome))
    passed = outcome.verdict == "pass"
    report.next = "sf approve final" if passed else "실패 출력을 보고 고쳐 커밋한 뒤 sf gate e2e"


def render_gate_e2e(report: Report, verbose: bool = False) -> str:
    """검사 판정이 있으면 관문 형식, 선행 조건 미충족이면 공통 형식."""
    if any(i.rule for i in report.items):
        return render_gate(report, verbose)
    return render_text(report, verbose)
