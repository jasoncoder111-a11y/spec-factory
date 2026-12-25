"""sf stamp <앱>: 업무 앱 찍기 조립과 출력 (T-35, F-06, 7-cli-spec §4).

빈칸을 채우는 모델은 sf.toml `[models]` stamp·stamp_server·stamp_url → SF_STAMP_URL 순으로 덮는다.
기본값은 문서 평가와 같은 서버(gpt-oss-20b, 8082)라 하나만 띄우면 된다 (docs/env.md).
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from sf.adapters.slot_workspace import ToolFailed
from sf.adapters.stamp_project import DOCS
from sf.adapters.store import SqliteSpecRepository
from sf.cli.check import EXIT_FAIL, _read_docs
from sf.cli.output import Item, Report
from sf.cli.project import CONFIG_FILE, RUNS_DIR, Project, usage_error
from sf.cli.review import (
    DEFAULT_REVIEWER,
    DEFAULT_SERVER,
    DEFAULT_URL,
    ReviewModelConfig,
    _models_section,
)
from sf.production.blueprint import UnsupportedSpec
from sf.production.ports import CheckOutcome, ModelServer
from sf.production.slot_fill import NotReady, SlotResult
from sf.production.slot_review import SlotNote, render_review
from sf.production.stamp import StampOutcome, StampProject, StampRefused, stamp_system
from sf.spec.services import unapproved_documents

EXIT_HUMAN = 2
_SHOWN_REASON = 200


@dataclass(frozen=True)
class StampOptions:
    """sf stamp 인자: 앱 이름, 채우기 여부, 진행 표시 여부, 프로젝트·모델 조립 함수."""

    app: str
    fill: bool
    show_progress: bool
    make_project: Callable[[Project, str], StampProject]
    make_model: Callable[[ReviewModelConfig], ModelServer]


def stamp_config(project: Project) -> ReviewModelConfig:
    """빈칸을 채울 모델의 조립 값."""
    models = _models_section(project)
    url = os.environ.get("SF_STAMP_URL") or models.get("stamp_url")
    return ReviewModelConfig(
        str(models.get("stamp", DEFAULT_REVIEWER)),
        str(models.get("stamp_server", DEFAULT_SERVER)),
        str(url or DEFAULT_URL),
    )


def _progress(folder: Path, shown: bool) -> Callable[[SlotResult], None]:
    """빈칸마다 결과를 기록하고, 화면이면 진행을 표준 오류로 보인다."""

    def note(result: SlotResult) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "slots.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(asdict(result), ensure_ascii=False) + "\n")
        if shown:
            state = "채움" if result.passed else "못 채움"
            print(f"  {result.name}: {state} (답 {result.tries}번)", file=sys.stderr, flush=True)

    return note


def run_stamp(
    report: Report, project: Project, conn: sqlite3.Connection, options: StampOptions
) -> None:
    """찍기·채우기·확인. 종료 코드 0 통과, 1 검사·명세 실패, 2 빈칸 남음, 3 선행 조건 미충족."""
    again = f"sf stamp {options.app}"
    config = stamp_config(project)
    out_dir = project.root / RUNS_DIR / report.run_id / "stamp"
    try:
        model = options.make_model(config) if options.fill else None
        target = options.make_project(project, options.app)
        progress = _progress(out_dir, options.show_progress)
        outcome = stamp_system(target, model, out_dir, progress)
    except StampRefused as exc:
        usage_error(report, str(exc), exc.next_step)
    except ToolFailed as exc:
        usage_error(report, f"도구를 돌리지 못했습니다: {exc}", f"도구를 확인한 뒤 {again}")
    except ValueError as exc:
        usage_error(report, f"모델 설정 오류: {exc}", f"{CONFIG_FILE} 를 고친 뒤 {again}")
    except UnsupportedSpec as exc:
        _failed(report, f"명세를 읽을 수 없습니다: {exc}", f"docs/ 를 고친 뒤 {again}")
    except NotReady as exc:
        _failed(
            report,
            f"빈칸을 채우기 전부터 검사가 떨어집니다: {exc}",
            f"명세나 시험을 고친 뒤 {again}",
        )
    else:
        missing = unapproved_documents(
            SqliteSpecRepository(conn), project.name, _read_docs(project), DOCS
        )
        _show(report, project, outcome, missing)
        sheet = _save_review(out_dir, outcome.review)
        _finish(report, outcome, options, config.url)
        if sheet is not None and report.exit_code == 0 and not outcome.left:
            shown = _relative(project, str(sheet))
            report.next = f"{shown} 의 규칙과 답을 견주어 보고, {report.next}"
        report.data = _data(project, outcome, options.app, config.name if options.fill else None)


def _failed(report: Report, message: str, next_step: str) -> None:
    report.items.append(Item("fail", message))
    report.exit_code = EXIT_FAIL
    report.next = next_step


def _slot_item(result: SlotResult) -> Item:
    if result.passed:
        return Item("pass", f"{result.name} — {result.tries}번째 답")
    last = " ".join(result.reasons[-1].split())[:_SHOWN_REASON] if result.reasons else ""
    return Item("waiting", f"{result.name} — 답 {result.tries}번이 모두 떨어짐", (last,))


def _review_item(note: SlotNote) -> Item:
    message = f"{note.name} — 바꿀 값을 보지 않고 옛 값을 읽습니다: {', '.join(note.stale)}"
    return Item("warn", message, ("이 값을 바꾸는 수정에서도 규칙이 맞는지 시험을 더해 확인",))


def _save_review(folder: Path, notes: tuple[SlotNote, ...]) -> Path | None:
    """채운 빈칸이 있으면 검토표를 남긴다."""
    if not notes:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "review.md"
    path.write_text(render_review(notes), encoding="utf-8")
    return path


def _relative(project: Project, path: str) -> str:
    target = Path(path)
    return str(target.relative_to(project.root)) if target.is_relative_to(project.root) else path


def _check_item(project: Project, check: CheckOutcome) -> Item:
    verdict = {"pass": "pass", "warn": "warn"}.get(check.verdict, "fail")
    detail = () if verdict == "pass" else (f"출력: {_relative(project, check.output_path)}",)
    message = f"{check.check_no} {check.name} — {check.metric or ''}"
    return Item(verdict, message, detail, rule=f"검사 {check.check_no}")  # type: ignore[arg-type]


def _show(report: Report, project: Project, outcome: StampOutcome, missing: list[str]) -> None:
    report.items.append(Item("pass", f"코드 찍기 — 파일 {outcome.files}개"))
    if missing:
        names = ", ".join(missing)
        report.items.append(Item("warn", f"승인되지 않은 명세로 찍었습니다: {names}"))
    report.items.extend(_slot_item(result) for result in outcome.results)
    report.items.extend(
        Item("waiting", f"{name} — 합격 시험이 없어 맡기지 않음") for name in outcome.untested
    )
    report.items.extend(_review_item(note) for note in outcome.review if note.stale)
    if outcome.left:
        message = f"남은 빈칸 {len(outcome.left)}개. 확인 검사는 다 채운 뒤에 합니다"
        report.items.append(Item("waiting", message, (", ".join(outcome.left),)))
    report.items.extend(_check_item(project, check) for check in outcome.checks)


def _finish(report: Report, outcome: StampOutcome, options: StampOptions, url: str) -> None:
    again = f"sf stamp {options.app}"
    if outcome.stopped is not None:
        usage_error(
            report,
            f"모델 서버가 답하지 않아 멈췄습니다: {url} ({outcome.stopped})",
            f"모델 서버를 띄운 뒤 다시 {again}. 채운 빈칸은 그대로 둡니다 (docs/env.md)",
        )
    elif outcome.left and not options.fill:
        report.next = again
    elif outcome.left:
        report.exit_code = EXIT_HUMAN
        report.next = f"명세·시험을 고치거나 rules.py 의 빈칸을 직접 채운 뒤 {again}"
    elif any(check.verdict == "fail" for check in outcome.checks):
        report.exit_code = EXIT_FAIL
        report.next = f"실패 출력을 보고 명세나 rules.py 를 고친 뒤 {again}"
    else:
        report.next = "git diff 로 확인해 커밋한 뒤 sf gate backend"


def _data(
    project: Project, outcome: StampOutcome, app: str, model: str | None
) -> dict[str, object]:
    return {
        "app": app,
        "model": model,
        "files": outcome.files,
        "slots": [{"name": r.name, "passed": r.passed, "tries": r.tries} for r in outcome.results],
        "untested": list(outcome.untested),
        "left": list(outcome.left),
        "checks": [
            {
                "check_no": c.check_no,
                "name": c.name,
                "verdict": c.verdict,
                "metric": c.metric,
                "output": _relative(project, c.output_path),
            }
            for c in outcome.checks
        ],
    }
