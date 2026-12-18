"""sf check: 명세 점검 조립과 출력 (T-09, F-04, AC-04.1~04.3, WF-F02, 7-cli-spec §1·§6)."""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime

from sf.adapters.store import SqliteSpecRepository
from sf.cli.output import (
    DETAIL_INDENT,
    LABELS,
    MAX_FAILURES,
    Item,
    Report,
    header,
    omitted,
)
from sf.cli.project import RUNS_DIR, Project, usage_error
from sf.spec.domain import (
    DOCUMENT_FILES,
    DOCUMENT_KINDS,
    DocumentsNotApproved,
    SpecVersionConflict,
    Violation,
)
from sf.spec.rules import RULES
from sf.spec.services import CheckResult, check_spec

EXIT_FAIL = 1
DOCS_DIR = "docs"


def _read_docs(project: Project) -> dict[str, str]:
    folder = project.root / DOCS_DIR
    return {
        name: (folder / name).read_text(encoding="utf-8")
        for name in DOCUMENT_KINDS
        if (folder / name).is_file()
    }


def run_check(
    report: Report,
    project: Project,
    conn: sqlite3.Connection,
    doc: str | None,
    clock: Callable[[], datetime],
) -> None:
    """docs/ 의 문서 8종을 점검해 report 를 채운다. 미승인·버전 충돌은 종료 코드 3."""
    report_path = (RUNS_DIR / report.run_id / f"{report.command}.json").as_posix()
    repo = SqliteSpecRepository(conn)
    try:
        result = check_spec(repo, project.name, _read_docs(project), report_path, clock)
    except DocumentsNotApproved as exc:
        usage_error(report, str(exc), f"문서를 승인한 뒤 sf check (sf approve {exc.kinds[0]})")
        return
    except SpecVersionConflict as exc:
        message = (
            f"{DOCUMENT_FILES[exc.kind]} {exc.version}: 공장 DB 의 같은 버전과 내용이 다릅니다."
            " 문서 버전을 올리세요"
        )
        usage_error(report, message, "문서 버전을 올리고 승인한 뒤 sf check")
        return
    _report(report, result, doc)


def _violation_dict(v: Violation) -> dict[str, object]:
    return {"rule": v.rule, "file": v.file, "line": v.line, "ref": v.ref, "message": v.message}


def _report(report: Report, result: CheckResult, doc: str | None) -> None:
    check = result.report
    counts = Counter(v.rule for v in check.violations)
    for rule_id, title, _ in RULES:
        if counts[rule_id]:
            report.items.append(
                Item("fail", f"{rule_id} {title}  {counts[rule_id]}건", rule=rule_id)
            )
        else:
            extra = f"  ID {check.item_count}개" if rule_id == "R-01" else ""
            report.items.append(Item("pass", f"{rule_id} {title}{extra}", rule=rule_id))
    shown = [v for v in check.violations if doc is None or v.file == DOCUMENT_FILES[doc]]
    report.items.extend(
        Item("fail", v.message, location=(v.file, v.line), rule=v.rule, ref=v.ref) for v in shown
    )
    report.data = {
        "documents": result.documents,
        "items": check.item_count,
        "links": check.link_count,
        "package_hash": result.package_hash,
        "rules_passed": check.rules_passed,
        "violations": [_violation_dict(v) for v in check.violations],
    }
    if check.violations:
        report.exit_code = EXIT_FAIL
        report.next = "위반 위치의 문서를 고친 뒤 다시 sf check"
    else:
        report.next = "sf plan"


def _where(item: Item) -> str:
    file, line = item.location or ("", None)
    return file if line is None else f"{file}:{line}"


def _summary(report: Report) -> list[str]:
    passed = report.data.get("rules_passed")
    if passed is None:
        return []
    total = len(report.data.get("violations", []))
    if total == 0:
        return ["", f"요약: 규칙 {len(RULES)}개 모두 통과"]
    return ["", f"요약: 규칙 {len(RULES)}개 중 {len(passed)}개 통과, 위반 {total}건"]


def render_check(report: Report, verbose: bool = False) -> str:
    """WF-F02: 규칙별 판정 줄 아래 위반 `<파일>:<줄>  <설명>`, 요약, 다음. 위반은 기본 첫 5개만."""
    lines = [header(report), ""]
    violations = [i for i in report.items if i.location is not None]
    shown = 0
    for item in (i for i in report.items if i.location is None):
        lines.append(f"{LABELS[item.verdict]} {item.message}")
        for v in (v for v in violations if item.rule is not None and v.rule == item.rule):
            if verbose or shown < MAX_FAILURES:
                lines.append(f"{DETAIL_INDENT}{_where(v)}  {v.message}")
                shown += 1
    if len(violations) > shown:
        lines.append(omitted(len(violations) - shown))
    lines.extend([*_summary(report), "", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)
