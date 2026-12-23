"""sf build-kit: 빌드 묶음 조립과 출력 (T-26, F-15, AC-15.6, 7-cli-spec §5·§6).

관련: BR-17(HEAD 의 유효한 final 승인), BR-18(해시 고정·SHA256SUMS), BR-28·NFR-08(라이선스 판정),
A-05(Windows wheel 내려받기와 공장 캐시).
"""

from __future__ import annotations

import platform
import sqlite3
import tomllib
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sf.adapters.git import GitWorkspace, backend_target
from sf.adapters.store import SqliteReleaseRepository
from sf.cli.output import DETAIL_INDENT, LABELS, MAX_FAILURES, Item, Report, Verdict, header
from sf.cli.project import CONFIG_FILE, RUNS_DIR, Project, usage_error
from sf.release.domain import (
    EXIT_FORBIDDEN,
    Component,
    problem_components,
    summary,
)
from sf.release.ports import PythonFetcher, WheelDownloader
from sf.release.report import local_time
from sf.release.services import KIT_DIR, KitOutcome, KitPorts, KitRequest, make_kit

RECORD_DIR = "build-kit"
SBOM_NOTE = "판정표: "
_VERDICT_OF_EXIT: dict[int, Verdict] = {0: "pass", 1: "fail", 2: "waiting"}
_STATE = {"forbidden": "금지", "unknown": "불명", "conditional": "승인 없음"}


@dataclass(frozen=True)
class BuildKitOptions:
    """sf build-kit 인자와 조립 함수: --version, --out, 내려받기 어댑터, 공장 캐시, 시계."""

    version: str | None
    out: str | None
    make_downloader: Callable[[], WheelDownloader]
    make_fetcher: Callable[[], PythonFetcher]
    cache_dir: Path
    clock: Callable[[], datetime]


def _settings(project: Project) -> tuple[str | None, str | None]:
    """sf.toml 의 [build] python, [project] version (날 값)."""
    data = tomllib.loads((project.root / CONFIG_FILE).read_text(encoding="utf-8"))
    python = data.get("build", {}).get("python")
    version = data.get("project", {}).get("version")
    return (None if python is None else str(python)), (None if version is None else str(version))


def _request(report: Report, project: Project, options: BuildKitOptions) -> KitRequest:
    python, version = _settings(project)
    out = Path(options.out).absolute() if options.out else project.root / KIT_DIR / report.run_id
    record = project.root / RUNS_DIR / report.run_id / RECORD_DIR
    return KitRequest(project.name, project.root, out, record, options.cache_dir, report.run_id,
                      platform.node() or "unknown", python, options.version or version)  # fmt: skip


def _summary_text(counts: dict[str, int]) -> str:
    return (f"허용 {counts['allowed']} · 조건부 {counts['conditional']}(승인 {counts['approved']})"
            f" · 불명 {counts['unknown']} · 금지 {counts['forbidden']}")  # fmt: skip


def _problem_line(c: Component) -> str:
    return f"{c.name} {c.version}  {c.license or '없음'}  {c.use or '-'}  {_STATE[c.verdict]}"


def _relative(project: Project, path: Path) -> str:
    try:
        return path.relative_to(project.root).as_posix()
    except ValueError:
        return str(path)


def _next_step(outcome: KitOutcome) -> str:
    if outcome.exit_code == 0:
        return f"USB 로 옮겨 Windows 에서 build.ps1 -Kit {outcome.kit}"
    if outcome.exit_code == EXIT_FORBIDDEN:
        return "금지 라이선스 구성을 빼거나 바꾸고(또는 확인한 라이선스를 예외에 적고) sf build-kit"
    return (
        "license-allowlist.toml 예외에 package·license 와 approved_by·approved_on 을 채운 뒤 "
        "sf build-kit"
    )


def _data(outcome: KitOutcome) -> dict[str, Any]:
    """§6 build-kit data. 종료 1·2 는 kit·sha256 없이."""
    data: dict[str, Any] = {
        "commit": outcome.commit,
        "version": outcome.version,
        "python": outcome.python,
        "wheels": outcome.wheels,
        "components": [asdict(c) for c in outcome.components],
        "summary": summary(outcome.components),
    }
    if outcome.kit is not None:
        data.update(kit=str(outcome.kit), sha256=outcome.sha256)
    return data


def _judged_items(project: Project, outcome: KitOutcome) -> list[Item]:
    approval = outcome.approval
    when = f"{local_time(approval.decided_at)[:10]} {approval.approver}" if approval else "-"
    detail = [_problem_line(c) for c in problem_components(outcome.components)]
    if outcome.exit_code and outcome.sbom_record is not None:
        detail.append(f"{SBOM_NOTE}{_relative(project, outcome.sbom_record)} (묶음은 지움)")
    items = [
        Item("pass", f"대상 커밋 {outcome.commit[:12]} · final 승인 {when}"),
        Item("pass", f"Python {outcome.python} · wheel {outcome.wheels}개"),
        Item(_VERDICT_OF_EXIT.get(outcome.exit_code, "fail"),
             f"라이선스 — {_summary_text(summary(outcome.components))}", tuple(detail),
             rule="BR-28"),
    ]  # fmt: skip
    if outcome.kit is not None:
        items.append(Item("pass", f"묶음 {outcome.kit}", (f"SHA256SUMS {outcome.sha256}",)))
    return items


def run_build_kit(
    report: Report, project: Project, conn: sqlite3.Connection, options: BuildKitOptions
) -> None:
    """빌드 묶음을 만들고 결과를 report 에 넣는다. 0 생성, 1 금지, 2 사람 판단, 3 선행 조건."""
    if backend_target(project.root) is None:
        usage_error(report, "git 저장소가 아닙니다", "프로젝트 폴더에서 sf build-kit")
        return
    ports = KitPorts(SqliteReleaseRepository(conn), GitWorkspace(project.root),
                     options.make_downloader(), options.make_fetcher())  # fmt: skip
    outcome = make_kit(ports, _request(report, project, options), options.clock)
    report.exit_code = outcome.exit_code
    if outcome.problems:
        report.items.extend(Item("fail", p.message, p.detail) for p in outcome.problems)
        report.next = " · ".join(dict.fromkeys(p.next_step for p in outcome.problems))
        return
    report.items.extend(_judged_items(project, outcome))
    report.data.update(_data(outcome))
    report.next = _next_step(outcome)


def _shown(detail: tuple[str, ...], verbose: bool) -> list[str]:
    """들여 쓴 줄은 기본 첫 5개만 (판정표 위치는 늘 보인다)."""
    notes = [d for d in detail if d.startswith(SBOM_NOTE)]
    rest = [d for d in detail if not d.startswith(SBOM_NOTE)]
    if verbose or len(rest) <= MAX_FAILURES:
        return rest + notes
    return [*rest[:MAX_FAILURES], f"외 {len(rest) - MAX_FAILURES}개 (--verbose)", *notes]


def render_build_kit(report: Report, verbose: bool = False) -> str:
    """머리, 판정 줄(대상 커밋·final 승인, Python·wheel 수, 라이선스 요약·문제 구성, 묶음), 다음."""
    lines = [header(report), ""]
    for item in report.items:
        lines.append(f"{LABELS[item.verdict]} {item.message}")
        lines.extend(DETAIL_INDENT + d for d in _shown(item.detail, verbose))
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)
