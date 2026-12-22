"""sf evidence: 빌드 결과 가져오기(--import)와 출력 (T-27, F-15, AC-15.5, BR-19, 7-cli-spec §5·§6).

T-28(F-17): 통과 결과의 반입 묶음(release_bundle) 줄과 data.bundle_sha256.

T-29(F-10): --import 가 없으면 증거 묶음을 만든다 (sf.cli.evidence_pack).
"""

from __future__ import annotations

import platform
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sf.adapters.store import SqliteReleaseRepository
from sf.cli.evidence_pack import run_evidence_pack
from sf.cli.output import Item, Report
from sf.cli.project import RUNS_DIR, Project, usage_error
from sf.release.domain import SMOKE_CHECK, BuildResult
from sf.release.ports import ReleaseTests
from sf.release.services import ImportOutcome, ImportRequest, import_build_result

RECORD_DIR = "build"
NEXT_PASS = "sf evidence (증거 묶음)"
NEXT_FAIL = (
    "까닭을 고친 뒤 같은 묶음으로 build.ps1 을 다시 돌리거나(빌드 PC 문제), 코드를 고쳐 "
    "sf build-kit 으로 새 묶음을 만들어 빌드한 build-result.json 으로 sf evidence --import"
)
_STATUS_TEXT = {"ready": "반입 가능", "build_failed": "빌드 실패"}


@dataclass(frozen=True)
class EvidenceOptions:
    """sf evidence 인자: --import 경로(없으면 증거 묶음), --previous, 시험 실행기 조립, 시계."""

    import_path: str | None
    previous: str | None
    make_tests: Callable[[Path], ReleaseTests]
    clock: Callable[[], datetime]


def _relative(project: Project, path: Path) -> str:
    try:
        return path.relative_to(project.root).as_posix()
    except ValueError:
        return str(path)


def _counts(result: BuildResult) -> str:
    """관문 검사 수 (검사 17 제외): 돈 것, 생략, 맥에서 도는 것 (WF-F08 과 같은 꼴)."""
    gate = [c for c in result.checks if c.no != SMOKE_CHECK]
    ran = [c for c in gate if c.verdict != "skipped"]
    mac = [c for c in gate if c.verdict == "skipped" and c.note.strip() == "맥"]
    skipped = len(gate) - len(ran) - len(mac)
    text = f"검사 {len(ran)}개"
    if skipped:
        text += f", 생략 {skipped}"
    if mac:
        text += f" · 맥 {len(mac)}"
    return text


def _build_item(result: BuildResult) -> Item:
    """빌드 결과 줄: 통과면 요약, 실패면 멈춘 단계와 실패한 검사."""
    if result.verdict == "pass":
        smoke = (
            "통과"
            if any(c.no == SMOKE_CHECK and c.verdict == "pass" for c in result.checks)
            else "-"
        )
        message = (f"빌드 결과 — 관문 통과({_counts(result)}) · 패키지 실행 시험 {smoke} · "
                   f"외부 연결 {result.network_blocked}")  # fmt: skip
        return Item("pass", message, rule="BR-19")
    failed = tuple(f"검사 {c.no} {c.name}: {c.note}".rstrip(": ") for c in result.checks
                   if c.verdict == "fail")  # fmt: skip
    step = result.failed_step or "알 수 없는 단계"
    return Item("fail", f"빌드 결과 — {step} 단계에서 멈춤 ({_counts(result)})", failed,
                rule="BR-19")  # fmt: skip


def _report_outcome(report: Report, project: Project, outcome: ImportOutcome) -> None:
    result, kit = outcome.result, outcome.kit
    assert result is not None and kit is not None and outcome.copy is not None
    report.items.append(
        Item(
            "pass",
            f"묶음 해시 일치 — {kit.path} · 커밋 {kit.commit[:7]} · {kit.version}",
            rule="BR-19",
        )  # fmt: skip
    )
    item = _build_item(result)
    detail = (
        *item.detail,
        f"빌드 PC: {result.memo or '-'} · {result.built_at}",
        f"기록: {_relative(project, outcome.copy)}",
        f"릴리스 {kit.version}: {kit.status} → {outcome.status} "
        f"({_STATUS_TEXT.get(outcome.status, outcome.status)})",
    )
    report.items.append(Item(item.verdict, item.message, detail, rule=item.rule))
    passed = result.verdict == "pass"
    if passed and result.bundle_sha256:
        report.items.append(Item("pass", f"반입 묶음 {result.bundle} {result.bundle_sha256[:12]}…"))
    report.next = NEXT_PASS if passed else NEXT_FAIL
    report.data.update(
        verdict=result.verdict,
        release_status=outcome.status,
        build_result_id=outcome.build_result_id,
        kit_sha256=result.kit_sha256,
        package_sha256=result.package_sha256,
        bundle_sha256=result.bundle_sha256 if passed else None,
        result_copy=str(outcome.copy),
    )


def run_evidence(
    report: Report, project: Project, conn: sqlite3.Connection, options: EvidenceOptions
) -> None:
    """--import 면 빌드 결과를 가져오고(0 통과 결과, 1 실패 결과·거부, 3 형식 오류), 없으면
    증거 묶음을 만든다."""
    if options.import_path is None:
        run_evidence_pack(report, project, conn, options.previous,
                          (options.make_tests, options.clock))  # fmt: skip
        return
    if options.previous is not None:
        usage_error(report, "--import 와 --previous 는 함께 쓸 수 없습니다",
                    "sf evidence --import <파일> 다음에 sf evidence --previous <버전>")  # fmt: skip
        return
    request = ImportRequest(
        project.name, Path(options.import_path).absolute(),
        project.root / RUNS_DIR / report.run_id / RECORD_DIR, report.run_id,
        platform.node() or "unknown", report.started_at.isoformat(),
    )  # fmt: skip
    outcome = import_build_result(SqliteReleaseRepository(conn), request, options.clock)
    report.exit_code = outcome.exit_code
    if outcome.problems:
        rule = "BR-19" if outcome.exit_code == 1 else None
        report.items.extend(Item("fail", p.message, p.detail, rule=rule)
                            for p in outcome.problems)  # fmt: skip
        report.next = " · ".join(dict.fromkeys(p.next_step for p in outcome.problems))
        return
    _report_outcome(report, project, outcome)
