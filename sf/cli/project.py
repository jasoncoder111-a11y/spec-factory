"""프로젝트 대상 명령 공통 조립: sf.toml 찾기, 실행 ID, 공장 DB 열기, 출력·기록 (7-cli-spec §1)."""

from __future__ import annotations

import json
import sqlite3
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sf.adapters.store import SchemaUpgradeError, SchemaVersionError, open_store
from sf.cli.output import Item, Report, envelope, new_run_id, render_text, save_run

EXIT_USAGE = 3
CONFIG_FILE = "sf.toml"
RUNS_DIR = Path(".sf") / "runs"


@dataclass(frozen=True)
class Project:
    """대상 프로젝트: sf.toml 이 있는 폴더와 프로젝트 이름."""

    root: Path
    name: str


@dataclass(frozen=True)
class CommandEnv:
    """명령 실행에 필요한 바깥 값: 공장 DB 경로, 시계, 출력 방식."""

    db_path: Path
    clock: Callable[[], datetime]
    as_json: bool
    verbose: bool


Body = Callable[[Report, Project, sqlite3.Connection], None]
Renderer = Callable[[Report, bool], str]


class ProjectNotFound(Exception):
    """sf.toml 이 있는 프로젝트 폴더를 찾지 못했다 (종료 코드 3)."""


def find_project(option: str | None, cwd: Path) -> Project:
    """--project 가 있으면 그 폴더, 없으면 현재 폴더에서 위로 올라가며 sf.toml 을 찾는다."""
    if option is not None:
        candidates = [Path(option).resolve()]
    else:
        start = cwd.resolve()
        candidates = [start, *start.parents]
    for folder in candidates:
        config = folder / CONFIG_FILE
        if config.is_file():
            data = tomllib.loads(config.read_text(encoding="utf-8"))
            name = str(data.get("project", {}).get("name") or folder.name)
            return Project(folder, name)
    raise ProjectNotFound(str(candidates[0]))


def usage_error(report: Report, message: str, next_step: str) -> None:
    """[실패] 한 줄과 다음 할 일, 종료 코드 3."""
    report.items.append(Item("fail", message))
    report.next = next_step
    report.exit_code = EXIT_USAGE


def _with_store(report: Report, project: Project, db_path: Path, body: Body) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = open_store(db_path)
    except SchemaUpgradeError as exc:
        usage_error(
            report,
            f"DB 스키마 업그레이드 실패(v1 → v{exc.expected}): {exc.reason} ({db_path})",
            f"DB 는 바뀌지 않았습니다. 백업 {exc.backup} 을 보관하고 문제를 알린 뒤 다시 실행",
        )
        return
    except SchemaVersionError as exc:
        usage_error(
            report,
            f"DB 스키마 버전 불일치: 현재 {exc.current}, 기대 {exc.expected} ({db_path})",
            "이 버전의 sf에 맞는 DB를 쓰거나 SF_DB로 다른 경로를 지정한 뒤 다시 실행",
        )
        return
    try:
        body(report, project, conn)
    finally:
        conn.close()


def _no_project(command: str, where: str) -> int:
    print(f"sf {command} · 프로젝트 없음 · 실행 ID 없음")
    print()
    print(f"[실패] {CONFIG_FILE} 를 찾지 못했습니다: {where}")
    print()
    print("다음: 프로젝트 폴더에서 실행하거나 --project <경로> 지정")
    return EXIT_USAGE


def run_project_command(
    command: str,
    option: str | None,
    env: CommandEnv,
    body: Body,
    render: Renderer = render_text,
) -> int:
    """프로젝트를 찾고 실행 ID를 붙여 body 를 돌린 뒤, 화면 또는 sf.v1 봉투로 내고 기록한다."""
    started = env.clock()
    try:
        project = find_project(option, Path.cwd())
    except ProjectNotFound as exc:
        return _no_project(command, str(exc))
    runs = project.root / RUNS_DIR
    run_id = new_run_id(runs, started.astimezone().date())
    report = Report(command, project.name, run_id, started)
    _with_store(report, project, env.db_path, body)
    ended = env.clock()
    save_run(runs, report, ended)
    if env.as_json:
        print(json.dumps(envelope(report, ended), ensure_ascii=False))
    else:
        print(render(report, env.verbose))
    return report.exit_code
