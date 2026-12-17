"""sf 명령 진입점: 해석·출력 형식·종료 코드·조립 (아키텍처 §7.1, 7-cli-spec.md)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from sf.adapters.github import GhCliGitHub
from sf.adapters.store import SchemaVersionError, open_store
from sf.cli.new import NewEnv, run_new
from sf.cli.output import Report, envelope, new_run_id, render_text, save_run

EXIT_USAGE = 3
DEFAULT_DB = Path(".sf") / "factory.sqlite3"
RUNS_DIR = Path(".sf") / "runs"
# 템플릿 원본은 공장 저장소의 templates/project/ (아키텍처 §7.1).
TEMPLATE_ROOT = Path(__file__).resolve().parents[2] / "templates" / "project"


class UsageError(Exception):
    """잘못된 인자 (종료 코드 3)."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _db_path() -> Path:
    return Path(os.environ.get("SF_DB", str(DEFAULT_DB)))


def _now() -> datetime:
    return datetime.now(UTC)


def _header(command: str) -> str:
    return f"sf {command} · 프로젝트 없음 · 실행 ID 없음"


def make_github() -> GhCliGitHub:
    """GitHub 어댑터 조립 지점 (gh CLI)."""
    return GhCliGitHub()


def _parser() -> _Parser:
    common = _Parser(add_help=False)
    common.add_argument("--json", action="store_true", help="sf.v1 JSON 봉투로 출력")
    common.add_argument("--verbose", action="store_true", help="생략한 항목도 모두 출력")
    parser = _Parser(prog="sf")
    commands = parser.add_subparsers(dest="command")
    new = commands.add_parser("new", parents=[common], help="프로젝트·문서 템플릿·저장소 생성")
    new.add_argument("name")
    new.add_argument("--dir", default=".", help="프로젝트를 만들 상위 폴더")
    new.add_argument("--no-github", action="store_true", help="로컬 저장소만 만든다")
    return parser


def _no_command(command: str) -> int:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    print(_header(command))
    try:
        open_store(path).close()
    except SchemaVersionError as exc:
        print(f"[실패] DB 스키마 버전 불일치: 현재 {exc.current}, 기대 {exc.expected} ({path})")
        print("다음: 이 버전의 sf에 맞는 DB를 쓰거나 SF_DB로 다른 경로를 지정한 뒤 다시 실행")
        return EXIT_USAGE
    print("[실패] 실행할 명령이 없습니다. 사용법: sf <명령> [옵션]")
    print("다음: sf <명령>")
    return EXIT_USAGE


def _new(args: argparse.Namespace) -> int:
    started = _now()
    report = Report("new", args.name, new_run_id(RUNS_DIR, started.astimezone().date()), started)
    github = None if args.no_github else make_github()
    env = NewEnv(_db_path(), TEMPLATE_ROOT, _now)
    run_new(report, args.name, Path(args.dir) / args.name, github, env)
    ended = _now()
    save_run(RUNS_DIR, report, ended)
    if args.json:
        print(json.dumps(envelope(report, ended), ensure_ascii=False))
    else:
        print(render_text(report, args.verbose))
    return report.exit_code


def main(argv: Sequence[str] | None = None) -> int:
    """sf 명령을 실행하고 종료 코드를 돌려준다 (7-cli-spec §1)."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    try:
        args = _parser().parse_args(args_list)
    except UsageError as exc:
        print(_header(" ".join(args_list)))
        print(f"[실패] 잘못된 인자: {exc}")
        print("다음: sf --help")
        return EXIT_USAGE
    if args.command == "new":
        return _new(args)
    return _no_command(" ".join(args_list))
