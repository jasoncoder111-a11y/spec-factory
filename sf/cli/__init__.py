"""sf 명령 진입점: 해석·출력 형식·종료 코드·조립 (아키텍처 §7.1, 7-cli-spec.md)."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sqlite3
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from sf.adapters.agent import OpenCodeAgent, server_alive
from sf.adapters.backend_gate import BackendGateTools
from sf.adapters.bench import FolderSuite, VmStatProbe
from sf.adapters.e2e_gate import E2EGateTools
from sf.adapters.git import GitWorkspace
from sf.adapters.github import GhCliGitHub, GhCliIssues, GhCliPullRequests
from sf.adapters.kit_download import PipWheelDownloader, PythonOrgFetcher
from sf.adapters.mock_server import PrismMock
from sf.adapters.model_server import GateReviewer, OpenAICompatibleServer, ServerReviewModel
from sf.adapters.release_tests import BackendReleaseTests
from sf.adapters.replay_gates import ReplayGateTools
from sf.adapters.stamp_project import DjangoStampProject
from sf.adapters.store import SchemaVersionError, open_store
from sf.adapters.tools import IssueGateTools, lint_drafts
from sf.cli.approve import ApproveOptions, render_approve, run_approve
from sf.cli.approve_backend import render_approve_backend, run_approve_backend
from sf.cli.approve_final import render_approve_final, run_approve_final
from sf.cli.bench import (
    DEFAULT_MODEL,
    DEFAULT_SUITE,
    BenchOptions,
    bench_url,
    render_bench,
    run_bench_command,
)
from sf.cli.build_kit import BuildKitOptions, render_build_kit, run_build_kit
from sf.cli.check import render_check, run_check
from sf.cli.draft import DraftOptions, run_draft
from sf.cli.evidence import EvidenceOptions, run_evidence
from sf.cli.gate import GateOptions, render_gate, render_gate_e2e, run_gate_backend, run_gate_e2e
from sf.cli.impact import render_impact, run_impact
from sf.cli.new import NewEnv, run_new
from sf.cli.output import Report, envelope, new_run_id, render_text, save_run
from sf.cli.plan import run_plan, run_plan_from_impact
from sf.cli.project import CommandEnv, Project, run_project_command
from sf.cli.replay import GATES, ReplayOptions, run_replay
from sf.cli.review import ReviewModelConfig, ReviewOptions, render_review, run_review
from sf.cli.run import (
    RunAdapters,
    RunConfig,
    RunOptions,
    combine_filters,
    draft_filter,
    render_run,
    run_run,
    spec_excerpt,
)
from sf.cli.stamp import StampOptions, run_stamp
from sf.cli.status import render_status, run_issue_detail, run_status, run_times
from sf.cli.sync import SyncLinks, run_sync
from sf.gate.ports import BackendProject, E2EProject, Reviewer
from sf.production.ports import BenchSuite, CodingAgent, ModelServer
from sf.production.stamp import StampProject
from sf.release.ports import PythonFetcher, ReleaseTests, ReplayGates, WheelDownloader
from sf.spec.domain import DOCUMENT_KINDS
from sf.spec.ports import ReviewModel

EXIT_USAGE = 3
DEFAULT_DB = Path(".sf") / "factory.sqlite3"
# 공장 캐시: 빌드 묶음의 Windows wheel(pip/)·Python 설치 파일(python/) (T-26, 아키텍처 §6).
DEFAULT_CACHE = Path(".cache") / "specfactory"
RUNS_DIR = Path(".sf") / "runs"
# 템플릿 원본은 공장 저장소의 templates/project/ (아키텍처 §7.1).
TEMPLATE_ROOT = Path(__file__).resolve().parents[2] / "templates" / "project"
# 자체 평가 세트 (T-20). 에이전트 작업 폴더에서 보이지 않는 공장 저장소의 bench/.
BENCH_ROOT = Path(__file__).resolve().parents[2] / "bench"


def issue_ref(text: str) -> int | str:
    """sf run 인자: GitHub 이슈 번호(숫자) 또는 작업 번호(T-01, 원격 없는 프로젝트).

    backend 확인 실패로 만든 수정 이슈(B<시각>-<항목>)도 작업 번호로 받는다 (AC-09.6).
    """
    if text.isdigit():
        return int(text)
    if re.fullmatch(r"T-\d+|B\d+-\d+", text):
        return text
    raise argparse.ArgumentTypeError(f"이슈 번호(숫자)나 작업 번호(T-01)가 아닙니다: {text}")


class UsageError(Exception):
    """잘못된 인자 (종료 코드 3)."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _db_path() -> Path:
    return Path(os.environ.get("SF_DB", str(DEFAULT_DB)))


def _now() -> datetime:
    return datetime.now(UTC)


def _cache_dir() -> Path:
    """공장 캐시: SF_CACHE_DIR, 없으면 ~/.cache/specfactory (T-26)."""
    configured = os.environ.get("SF_CACHE_DIR")
    return Path(configured) if configured else Path.home() / DEFAULT_CACHE


def _header(command: str) -> str:
    return f"sf {command} · 프로젝트 없음 · 실행 ID 없음"


def make_github() -> GhCliGitHub:
    """GitHub 어댑터 조립 지점 (gh CLI)."""
    return GhCliGitHub()


def make_issue_tracker() -> GhCliIssues:
    """이슈 추적기 조립 지점 (gh CLI, T-13)."""
    return GhCliIssues()


def make_review_model(config: ReviewModelConfig) -> ReviewModel:
    """평가 모델 조립 지점 (T-11). localhost 가 아니거나 모르는 서버 종류면 ValueError."""
    server = OpenAICompatibleServer(config.server, model=config.name, base_url=config.url)
    return ServerReviewModel(server, config.name)


def make_run_adapters(project: Project, config: RunConfig) -> RunAdapters:
    """sf run 어댑터 조립 지점 (T-14·T-25): OpenCode, git, 관문, gh PR, 문서, 모델 서버, 목 서버.

    테스트 거르기는 명세 대조에 초안 린트를 더한다 (T-22).
    """
    git = GitWorkspace(project.root)
    return RunAdapters(
        OpenCodeAgent(project.root, config.opencode_model, config.url),
        git,
        IssueGateTools(project.root, config.protect),
        GhCliPullRequests(project.root),
        spec_excerpt(project),
        OpenAICompatibleServer(config.server, config.profile.name, config.url),
        PrismMock(project.root),
        combine_filters(draft_filter(project), lint_drafts(project.root)),
        git,
    )


def make_draft_model(config: ReviewModelConfig) -> ReviewModel:
    """작성 모델 조립 지점 (T-31). 질문 하나를 보내는 경계는 평가 모델과 같다."""
    return make_review_model(config)


def make_stamp_project(project: Project, app: str) -> StampProject:
    """업무 앱을 찍을 프로젝트 조립 지점 (T-35)."""
    return DjangoStampProject(project.root, app)


def make_stamp_model(config: ReviewModelConfig) -> ModelServer:
    """규칙 빈칸을 채울 모델 조립 지점 (T-35). localhost 가 아니면 ValueError (NFR-03)."""
    return OpenAICompatibleServer(config.server, model=config.name, base_url=config.url)


def make_wheel_downloader() -> WheelDownloader:
    """Windows wheel 내려받기 조립 지점 (T-26): 공장 파이썬의 pip download."""
    return PipWheelDownloader()


def make_python_fetcher() -> PythonFetcher:
    """Python 설치 파일 내려받기 조립 지점 (T-26): python.org."""
    return PythonOrgFetcher()


def make_release_tests(root: Path) -> ReleaseTests:
    """릴리스 커밋의 시험 실행기 조립 지점 (T-29)."""
    return BackendReleaseTests(root)


def make_replay_gates(project: Project) -> ReplayGates:
    """재현 실행의 관문 조립 지점 (T-32)."""
    return ReplayGateTools(project.root)


def ask_user(prompt: str) -> str:
    """대화형 입력 조립 지점 (sf approve, T-12)."""
    return input(prompt)


def _approver() -> str:
    """승인자: SF_APPROVER, 없으면 로그인 이름 (AC-09.1)."""
    return os.environ.get("SF_APPROVER") or getpass.getuser()


__all__ = [
    "ReviewModelConfig",
    "ask_user",
    "main",
    "make_draft_model",
    "make_python_fetcher",
    "make_release_tests",
    "make_replay_gates",
    "make_review_model",
    "make_run_adapters",
    "make_stamp_model",
    "make_stamp_project",
    "make_wheel_downloader",
]


def _parser() -> _Parser:
    common = _Parser(add_help=False)
    common.add_argument("--json", action="store_true", help="sf.v1 JSON 봉투로 출력")
    common.add_argument("--verbose", action="store_true", help="생략한 항목도 모두 출력")
    in_project = _Parser(add_help=False, parents=[common])
    in_project.add_argument("--project", help="대상 프로젝트 (없으면 위로 sf.toml 을 찾는다)")
    parser = _Parser(prog="sf")
    commands = parser.add_subparsers(dest="command")
    new = commands.add_parser("new", parents=[common], help="프로젝트·문서 템플릿·저장소 생성")
    new.add_argument("name")
    new.add_argument("--dir", default=".", help="프로젝트를 만들 상위 폴더")
    new.add_argument("--no-github", action="store_true", help="로컬 저장소만 만든다")
    draft = commands.add_parser("draft", parents=[in_project], help="문서 초안과 질문 목록")
    draft.add_argument("doc", choices=list(DOCUMENT_KINDS.values()))
    draft.add_argument("--notes", metavar="파일", help="입력 메모 (기본: notes/*.md)")
    check = commands.add_parser("check", parents=[in_project], help="명세 ID·참조 점검")
    check.add_argument("--doc", choices=list(DOCUMENT_KINDS.values()), help="이 문서의 위반만 보기")
    review = commands.add_parser("review", parents=[in_project], help="문서 5개 기준 평가")
    review.add_argument("doc", choices=list(DOCUMENT_KINDS.values()))
    review.add_argument("--model", help="평가 모델 이름 (기본: 리뷰 모델)")
    run = commands.add_parser("run", parents=[in_project], help="이슈 실행 루프")
    run.add_argument(
        "number", nargs="?", type=issue_ref,
        help="이슈 번호 또는 작업 번호 T-xx (없으면 준비된 다음 이슈)",
    )  # fmt: skip
    run.add_argument("--human", action="store_true", help="사람이 고친 커밋을 관문에 올린다")
    run.add_argument("--minutes", type=_minutes, metavar="분",
                     help="사람이 고치는 데 쓴 시간 (--human 에 필수)")  # fmt: skip
    run.add_argument("--max-retry", type=int, default=3, help="재시도 상한 (기본 3, BR-10)")
    bench = commands.add_parser("bench", parents=[common], help="자체 평가 세트")
    bench.add_argument("--models", help="쉼표로 나눈 OpenCode 모델 이름 (provider/model)")
    bench.add_argument("--prompts", metavar="폴더", help="프롬프트 템플릿 *.md 폴더")
    bench.add_argument("--suite", default=DEFAULT_SUITE, help=f"세트 이름 (기본 {DEFAULT_SUITE})")
    bench.add_argument("--max-retry", type=int, default=3, help="패키지당 시도 상한 (기본 3)")
    gate = commands.add_parser("gate", parents=[in_project], help="백엔드 마감 관문·E2E 관문")
    gate.add_argument("target", choices=["backend", "e2e"])
    gate.add_argument("--skip-review", action="store_true", help="검토 모델 의견 생략 (backend)")
    approve = commands.add_parser(
        "approve", parents=[in_project], help="문서·backend·final 승인·반려"
    )
    approve.add_argument("stage", choices=[*DOCUMENT_KINDS.values(), "backend", "final"])
    approve.add_argument("--reject", action="store_true", help="반려한다 (사유 필수)")
    approve.add_argument("--comment", help="의견·반려 사유")
    plan = commands.add_parser("plan", parents=[in_project], help="실행계획 → GitHub 이슈")
    scope = plan.add_mutually_exclusive_group()
    scope.add_argument("--dry-run", action="store_true", help="만들 이슈만 보기")
    scope.add_argument("--from-impact", metavar="ID", help="영향 범위 후보 작업만 이슈로")
    plan.add_argument("--no-github", action="store_true", help="공장 DB 에만 기록한다")
    commands.add_parser("sync", parents=[in_project], help="GitHub 와 공장 DB 맞추기")
    status = commands.add_parser("status", parents=[in_project], help="진행 현황·이슈 상세")
    status.add_argument("issue", nargs="?", metavar="번호", help="이슈 번호 또는 작업 번호(T-xx)")
    status.add_argument("--time", action="store_true", help="이슈별 에이전트·사람 시간 표")
    for add in (_add_stamp, _add_build_kit, _add_evidence, _add_replay):
        add(commands, in_project)
    impact = commands.add_parser("impact", parents=[in_project], help="변경 영향 범위")
    impact.add_argument("item_key", metavar="ID")
    impact.add_argument("--depth", type=_positive, help="추적 링크를 따라갈 단계 수")
    return parser


def _add_stamp(commands: Any, in_project: _Parser) -> None:
    stamp = commands.add_parser("stamp", parents=[in_project], help="명세에서 업무 앱 찍기")
    stamp.add_argument("app", metavar="앱", help="backend/apps/ 아래에 둘 앱 이름 (예: safety)")
    stamp.add_argument("--no-fill", action="store_true", help="규칙 빈칸을 모델로 채우지 않는다")


def _add_build_kit(commands: Any, in_project: _Parser) -> None:
    kit = commands.add_parser("build-kit", parents=[in_project], help="USB 빌드 묶음 만들기")
    kit.add_argument("--version", help="릴리스 버전 x.y.z (기본: sf.toml [project] version)")
    kit.add_argument("--out", metavar="경로", help="묶음 폴더 (기본: build-kit/<RUN-ID>)")


def _add_evidence(commands: Any, in_project: _Parser) -> None:
    evidence = commands.add_parser(
        "evidence", parents=[in_project], help="증거 묶음 만들기, 빌드 결과 가져오기"
    )
    evidence.add_argument(
        "--import", dest="import_path", metavar="build-result.json",
        help="Windows 빌드 결과를 공장 DB 에 기록",
    )  # fmt: skip
    evidence.add_argument(
        "--previous", metavar="버전", help="차이를 견줄 이전 릴리스 (기본: 마지막 증거 묶음)"
    )


def _add_replay(commands: Any, in_project: _Parser) -> None:
    replay = commands.add_parser("replay", parents=[in_project], help="납품 커밋의 관문 재현")
    replay.add_argument("version", metavar="릴리스", help="증거 묶음이 있는 릴리스 버전")
    replay.add_argument(
        "--gate", choices=GATES, help="이 관문만 (기본: 증거 묶음에 있는 관문 모두)"
    )


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("1 이상이어야 합니다")
    return number


def _minutes(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("0 이상이어야 합니다")
    return number


def _env(args: argparse.Namespace) -> CommandEnv:
    return CommandEnv(_db_path(), _now, args.json, args.verbose)


def _plan(args: argparse.Namespace) -> int:
    tracker = None if args.no_github or args.dry_run else make_issue_tracker()
    key = args.from_impact

    def body(report: Report, project: Project, conn: sqlite3.Connection) -> None:
        if key is not None:
            run_plan_from_impact(report, project, conn, tracker, key)
        else:
            run_plan(report, project, conn, tracker, args.dry_run)

    return run_project_command("plan", args.project, _env(args), body)


def _check(args: argparse.Namespace) -> int:
    return run_project_command(
        "check",
        args.project,
        _env(args),
        lambda report, project, conn: run_check(report, project, conn, args.doc, _now),
        render_check,
    )


def _draft(args: argparse.Namespace) -> int:
    options = DraftOptions(args.doc, args.notes, make_draft_model, _now, TEMPLATE_ROOT)
    return run_project_command(
        "draft",
        args.project,
        _env(args),
        lambda report, project, conn: run_draft(report, project, conn, options),
    )


def _stamp(args: argparse.Namespace) -> int:
    options = StampOptions(
        args.app, not args.no_fill, not args.json,
        lambda p, app: make_stamp_project(p, app), lambda config: make_stamp_model(config),
    )  # fmt: skip
    return run_project_command(
        "stamp",
        args.project,
        _env(args),
        lambda report, project, conn: run_stamp(report, project, conn, options),
    )


def _review(args: argparse.Namespace) -> int:
    options = ReviewOptions(args.doc, args.model, make_review_model, _now)
    return run_project_command(
        "review",
        args.project,
        _env(args),
        lambda report, project, conn: run_review(report, project, conn, options),
        render_review,
    )


def _run(args: argparse.Namespace) -> int:
    options = RunOptions(
        args.number, args.human, args.max_retry, lambda p, c: make_run_adapters(p, c), _now,
        args.minutes,
    )  # fmt: skip
    return run_project_command(
        "run",
        args.project,
        _env(args),
        lambda report, project, conn: run_run(report, project, conn, options),
        render_run,
    )


def make_backend_project(project: Project) -> BackendProject:
    """마감 관문 어댑터 조립 지점 (T-19)."""
    return BackendGateTools(project.root)


def make_gate_reviewer(config: ReviewModelConfig) -> Reviewer:
    """검토 모델 조립 지점 (T-19). 문서 평가 모델과 같은 리뷰 모델을 쓴다 (BR-06)."""
    return GateReviewer(make_review_model(config))


def make_e2e_project(project: Project) -> E2EProject:
    """E2E 관문 어댑터 조립 지점 (T-23)."""
    return E2EGateTools(project.root)


def _gate(args: argparse.Namespace) -> int:
    if args.target == "e2e":
        return run_project_command(
            "gate e2e",
            args.project,
            _env(args),
            lambda report, project, conn: run_gate_e2e(
                report, project, conn, lambda p: make_e2e_project(p), _now
            ),
            render_gate_e2e,
        )
    options = GateOptions(
        args.skip_review, lambda p: make_backend_project(p), lambda c: make_gate_reviewer(c), _now
    )
    return run_project_command(
        "gate backend",
        args.project,
        _env(args),
        lambda report, project, conn: run_gate_backend(report, project, conn, options),
        render_gate,
    )


def _approve(args: argparse.Namespace) -> int:
    options = ApproveOptions(
        args.stage, args.reject, args.comment, _approver(), lambda p: ask_user(p), _now
    )
    if args.stage == "backend":
        return run_project_command(
            "approve backend",
            args.project,
            _env(args),
            lambda report, project, conn: run_approve_backend(
                report, project, conn, options, lambda: make_issue_tracker()
            ),
            render_approve_backend,
        )
    if args.stage == "final":
        return run_project_command(
            "approve final",
            args.project,
            _env(args),
            lambda report, project, conn: run_approve_final(
                report, project, conn, options, lambda: make_issue_tracker()
            ),
            render_approve_final,
        )
    return run_project_command(
        "approve",
        args.project,
        _env(args),
        lambda report, project, conn: run_approve(report, project, conn, options),
        render_approve,
    )


def _build_kit(args: argparse.Namespace) -> int:
    options = BuildKitOptions(
        args.version, args.out, lambda: make_wheel_downloader(), lambda: make_python_fetcher(),
        _cache_dir(), _now,
    )  # fmt: skip
    return run_project_command(
        "build-kit",
        args.project,
        _env(args),
        lambda report, project, conn: run_build_kit(report, project, conn, options),
        render_build_kit,
    )


def _evidence(args: argparse.Namespace) -> int:
    options = EvidenceOptions(args.import_path, args.previous,
                              lambda root: make_release_tests(root), _now)  # fmt: skip
    return run_project_command(
        "evidence",
        args.project,
        _env(args),
        lambda report, project, conn: run_evidence(report, project, conn, options),
    )


def _impact(args: argparse.Namespace) -> int:
    return run_project_command(
        "impact",
        args.project,
        _env(args),
        lambda report, project, conn: run_impact(report, project, conn, args.item_key, args.depth),
        render_impact,
    )


def _sync(args: argparse.Namespace) -> int:
    now = _now()

    def body(report: Report, project: Project, conn: sqlite3.Connection) -> None:
        git = GitWorkspace(project.root)
        tracker = make_issue_tracker() if git.has_remote() else None
        run_sync(report, project, conn, SyncLinks(tracker, git.merged, git), now)

    return run_project_command("sync", args.project, _env(args), body)


def _status(args: argparse.Namespace) -> int:
    key = args.issue
    if args.time:
        return run_project_command("status", args.project, _env(args), run_times, render_status)
    body = run_status if key is None else (lambda r, p, c: run_issue_detail(r, p, c, key))
    return run_project_command("status", args.project, _env(args), body, render_status)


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


def make_bench_agent(model: str, workspace: Path) -> CodingAgent:
    """평가용 에이전트 조립 지점 (T-20): 작업 폴더마다 OpenCode."""
    return OpenCodeAgent(workspace, model, bench_url())


def make_bench_suite(folder: Path) -> BenchSuite:
    return FolderSuite(folder, TEMPLATE_ROOT / "opencode.json")


def _replay(args: argparse.Namespace) -> int:
    options = ReplayOptions(args.version, args.gate, lambda p: make_replay_gates(p), _now)
    return run_project_command(
        "replay",
        args.project,
        _env(args),
        lambda report, project, conn: run_replay(report, project, conn, options),
    )


def _bench(args: argparse.Namespace) -> int:
    started = _now()
    report = Report("bench", "factory", new_run_id(RUNS_DIR, started.astimezone().date()), started)
    models = tuple(m.strip() for m in (args.models or DEFAULT_MODEL).split(",") if m.strip())
    options = BenchOptions(
        models, Path(args.prompts) if args.prompts else None, args.suite, args.max_retry,
        BENCH_ROOT, bench_url(), lambda d: make_bench_suite(d),
        lambda m, w: make_bench_agent(m, w), VmStatProbe, server_alive, _now,
    )  # fmt: skip
    db = _db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = open_store(db)
    try:
        run_bench_command(report, conn, options)
    finally:
        conn.close()
    ended = _now()
    save_run(RUNS_DIR, report, ended)
    if args.json:
        print(json.dumps(envelope(report, ended), ensure_ascii=False))
    else:
        print(render_bench(report, args.verbose))
    return report.exit_code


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
    commands = {
        "new": _new,
        "draft": _draft,
        "check": _check,
        "review": _review,
        "approve": _approve,
        "stamp": _stamp,
        "run": _run,
        "gate": _gate,
        "bench": _bench,
        "plan": _plan,
        "sync": _sync,
        "status": _status,
        "impact": _impact,
        "build-kit": _build_kit,
        "evidence": _evidence,
        "replay": _replay,
    }
    if args.command in commands:
        return commands[args.command](args)
    return _no_command(" ".join(args_list))
