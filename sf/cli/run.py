"""sf run: 이슈 실행 루프 조립과 출력 (T-14, F-06, AC-06.1~06.6, WF-F04, 7-cli-spec §4).

설정은 sf.toml `[models]` author·author_server·author_url·opencode_model 과
`[models.author_profile]`(model_hash·quantization·context_length·sampling·license·
model_card)을 읽고,
환경 변수 SF_AUTHOR_URL 이 서버 주소를 덮는다. 기본값은 docs/env.md 의 맥북 구성이다.
"""

from __future__ import annotations

import json
import os
import platform
import sqlite3
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sf.adapters.store import SqliteRunRepository
from sf.approval.ports import ChangeHistory
from sf.cli.approve_backend import REAPPROVE, check_backend_approval
from sf.cli.check import DOCS_DIR, _read_docs
from sf.cli.output import LABELS, Item, Report, header
from sf.cli.project import CONFIG_FILE, RUNS_DIR, Project, usage_error
from sf.cli.review import DEFAULT_AUTHOR, DEFAULT_SERVER, _models_section
from sf.gate.backend import GUIDE_PATH
from sf.gate.drafts import draft_findings
from sf.production.domain import (
    BackendNotApproved,
    IssueNotRunnable,
    UncommittedFiles,
    parse_plan_tasks,
)
from sf.production.ports import (
    CodingAgent,
    ContextSource,
    IssueGate,
    MockServer,
    ModelProfile,
    ModelServer,
    PullRequests,
    RunIssue,
    Workspace,
)
from sf.production.services import (
    AttemptReport,
    RunOutcome,
    RunPorts,
    RunRequest,
    TestFilter,
    run_issue,
)
from sf.spec.domain import excerpt, screen_excerpt

DEFAULT_AUTHOR_URL = "http://127.0.0.1:8081"
# docs/env.md §3: 주 모델 파일과 크기. 큰 파일을 실행마다 해시하지 않고 이름·크기로 식별한다.
DEFAULT_PROFILE: dict[str, Any] = {
    "model_hash": "file:Qwen3.5-9B-Q4_K_M.gguf:5680522464",
    "quantization": "Q4_K_M",
    "context_length": 131072,
    "sampling": {},
    "license": "Apache-2.0",
    "model_card": "docs/env.md",
}
EXIT_FAIL, EXIT_NEEDS_HUMAN, EXIT_USAGE = 1, 2, 3
_STAGE_TEXT = {"plan": "계획", "test": "테스트", "implement": "구현", "gate": "관문"}
_ISSUE_WIDTH = 28


@dataclass(frozen=True)
class RunConfig:
    """생성 모델 조립 값: 프로필, 서버 종류, 주소, OpenCode 모델 이름(provider/model)."""

    profile: ModelProfile
    server: str
    url: str
    opencode_model: str
    protect: tuple[str, ...] = ()


@dataclass(frozen=True)
class RunAdapters:
    """sf run 이 끼우는 바깥 어댑터 (저장소는 명령의 DB 연결로 만든다)."""

    agent: CodingAgent
    workspace: Workspace
    gate: IssueGate
    pulls: PullRequests
    context: ContextSource
    model: ModelServer
    mock: MockServer | None
    test_filter: TestFilter
    history: ChangeHistory


@dataclass(frozen=True)
class RunOptions:
    """sf run 인자와 조립 함수."""

    number: int | str | None
    human: bool
    max_retry: int
    make_adapters: Callable[[Project, RunConfig], RunAdapters]
    clock: Callable[[], datetime]
    human_minutes: int | None = None


class SpecExcerpt:
    """docs/ 의 문서 8종에서 관련 ID 부분만 꺼낸다 (AC-06.2)."""

    def __init__(self, docs: Mapping[str, str], guide: str = "") -> None:
        self._docs = docs
        self._guide = guide

    def excerpt(self, keys: Sequence[str]) -> str:
        return excerpt(self._docs, keys)

    def screen(self, keys: Sequence[str]) -> str:
        """화면 이슈: 와이어프레임 해당 절과 통합 가이드만 (T-22)."""
        wireframe = screen_excerpt(self._docs, keys) or "(관련 와이어프레임 절이 없음)"
        return f"{wireframe}\n\n{self._guide or f'({GUIDE_PATH} 가 없음)'}".strip()


def spec_excerpt(project: Project) -> SpecExcerpt:
    guide = project.root / GUIDE_PATH
    return SpecExcerpt(
        _read_docs(project), guide.read_text(encoding="utf-8") if guide.is_file() else ""
    )


def draft_filter(project: Project) -> TestFilter:
    """테스트 초안을 이 프로젝트의 7-swagger.json 과 견준다 (T-22). 명세가 없으면 형식만 본다."""
    swagger = project.root / DOCS_DIR / "7-swagger.json"

    def check(files: Mapping[str, str]) -> tuple[str, ...]:
        spec = json.loads(swagger.read_text(encoding="utf-8")) if swagger.is_file() else {}
        return draft_findings(files, spec)

    return check


def combine_filters(*filters: TestFilter) -> TestFilter:
    """테스트 거르기를 차례로 모두 부르고 사유를 이어 붙인다 (T-22: 명세 대조 + 린트)."""

    def check(files: Mapping[str, str]) -> tuple[str, ...]:
        return tuple(reason for one in filters for reason in one(files))

    return check


def run_config(project: Project) -> RunConfig:
    """sf.toml [models] 와 [models.author_profile], SF_AUTHOR_URL 로 생성 모델 설정을 만든다."""
    models = _models_section(project)
    raw = models.get("author_profile", {})
    given = raw if isinstance(raw, dict) else {}
    values = {**DEFAULT_PROFILE, **given}
    name = str(models.get("author", DEFAULT_AUTHOR))
    profile = ModelProfile(
        name,
        str(values["model_hash"]),
        str(values["quantization"]),
        int(values["context_length"]),
        json.dumps(values["sampling"], ensure_ascii=False, sort_keys=True),
        str(values["license"]),
        str(values["model_card"]),
    )
    url = os.environ.get("SF_AUTHOR_URL") or models.get("author_url") or DEFAULT_AUTHOR_URL
    opencode = models.get("opencode_model") or f"llamacpp/{name}"
    server = str(models.get("author_server", DEFAULT_SERVER))
    return RunConfig(profile, server, str(url), opencode, _protected(project))


def _protected(project: Project) -> tuple[str, ...]:
    """sf.toml [protect] files: 테스트 보호와 같이 지키는 파일 (BR-21, 아키텍처 §3.3)."""
    data = tomllib.loads((project.root / CONFIG_FILE).read_text(encoding="utf-8"))
    files = data.get("protect", {}).get("files", [])
    return tuple(str(f) for f in files) if isinstance(files, list) else ()


def _issue_line(issue: RunIssue) -> str:
    return f"#{issue.github_number or issue.task_key} [{issue.area.upper()}] {issue.title}"


def _attempt_marks(attempt: AttemptReport, gate_passed: bool | None) -> str:
    marks = []
    for stage, text in _STAGE_TEXT.items():
        if stage in attempt.stages and stage != "gate":
            mark = "✓" if attempt.outcome != "aborted" or stage != attempt.stages[-1] else "…"
            marks.append(f"{text} {mark}")
        elif stage == "gate" and gate_passed is not None:
            marks.append(f"관문 {'✓' if gate_passed else '✗'}")
    return " ".join(marks)


def _attempt_rows(outcome: RunOutcome, max_retry: int) -> list[dict[str, Any]]:
    """시도 행. retry 는 그 시도 단계의 실패 수/상한이다 (BR-10 단계별, T-22).

    이어서 한 실행이면 지난 시도의 단계별 실패부터 센다.
    """
    rows = []
    failures = dict(outcome.stage_failures)
    for attempt in outcome.attempts:
        if attempt.outcome == "fail" and attempt.author == "agent":
            failures[attempt.role] = failures.get(attempt.role, 0) - 1
    for attempt in outcome.attempts:
        gate = None if "gate" not in attempt.stages else attempt.outcome == "pass"
        failed = attempt.outcome == "fail"
        if failed:
            failures[attempt.role] = failures.get(attempt.role, 0) + 1
        rows.append(
            {
                "seq": attempt.seq,
                "role": attempt.role,
                "author": attempt.author,
                "outcome": attempt.outcome,
                "stages": list(attempt.stages),
                "marks": _attempt_marks(attempt, gate),
                "retry": f"{failures[attempt.role]}/{max_retry}" if failed else "",
                "failed": [
                    {"check_no": c.check_no, "name": c.name, "metric": c.metric,
                     "output": c.output_path}
                    for c in attempt.failed_checks
                ],
                "changed_tests": list(attempt.changed_tests),
                "rejected_tests": list(attempt.rejected_tests),
            }
        )  # fmt: skip
    return rows


def _next_step(outcome: RunOutcome, label: str) -> str:
    if outcome.verdict == "pass" and outcome.pr_number is None:
        return f"브랜치 {outcome.branch} 를 검토해 main 에 병합한 뒤 sf sync"
    if outcome.verdict == "pass":
        return f"PR #{outcome.pr_number} 을 검토·병합한 뒤 sf sync"
    if outcome.verdict == "needs_human":
        return f"sf status {label}"
    if outcome.verdict == "aborted":
        return f"모델 서버를 띄운 뒤 다시 sf run {label} (docs/env.md §7)"
    if outcome.pr_error:
        return f"gh auth status 로 GitHub 연결을 확인한 뒤 다시 sf run {label}"
    return f"고친 뒤 다시 sf run {label} --human --minutes <분> 또는 sf status {label}"


def _relative(project: Project, path: Path) -> str:
    try:
        return str(path.relative_to(project.root))
    except ValueError:
        return str(path)


def _report(report: Report, issue: RunIssue, outcome: RunOutcome, options: RunOptions) -> None:
    label = str(issue.github_number or issue.task_key)
    report.data.update(
        issue={"number": issue.github_number, "task": issue.task_key, "area": issue.area,
               "title": issue.title, "line": _issue_line(issue)},
        verdict=outcome.verdict,
        attempts=_attempt_rows(outcome, options.max_retry),
        pr_number=outcome.pr_number,
        retries=outcome.retries,
        human=options.human,
        mock_url=outcome.mock_url,
        set_aside=[{"label": a.label, "paths": list(a.paths)} for a in outcome.set_aside],
    )  # fmt: skip
    for aside in outcome.set_aside:
        message = f"파일 {len(aside.paths)}개를 git stash 에 치워 둠 (이름: {aside.label})"
        report.items.append(Item("warn", message, aside.paths))
    changed = outcome.attempts[-1].changed_tests if outcome.attempts else ()
    if changed:
        message = f"테스트 작성 뒤 바뀐 테스트 {len(changed)}건 — 검토 때 확인 (BR-21)"
        report.items.append(Item("warn", message, changed))
    if outcome.mock_url:
        report.items.append(
            Item("pass", f"스웨거 목 서버 {outcome.mock_url} (docs/7-swagger.json)")
        )
    elif outcome.mock_error:
        report.items.append(Item("warn", f"목 서버를 띄우지 못함: {outcome.mock_error}"))
    if outcome.verdict == "needs_human":
        report.items.append(Item("waiting", f"#{label} 상태를 '사람 필요'로 바꿈"))
        report.exit_code = EXIT_NEEDS_HUMAN
    elif outcome.verdict == "aborted":
        report.items.append(
            Item("fail", "모델 서버가 응답하지 않아 시도를 멈췄습니다 (횟수에 넣지 않음)")
        )
        report.exit_code = EXIT_FAIL
    elif outcome.verdict == "fail":
        message = f"PR 을 열지 못했습니다: {outcome.pr_error}" if outcome.pr_error else "관문 실패"
        report.items.append(Item("fail", message))
        report.exit_code = EXIT_FAIL
    report.next = _next_step(outcome, label)


def _idle(report: Report, outcome: RunOutcome, invalidated: bool) -> None:
    blocked = f" (fe {outcome.blocked_fe}건은 backend 승인 전)" if outcome.blocked_fe else ""
    report.items.append(Item("waiting", f"준비된 이슈가 없습니다{blocked}"))
    report.data.update(verdict="idle", blocked_fe=outcome.blocked_fe)
    report.next = REAPPROVE if invalidated else "sf status"


def run_run(
    report: Report, project: Project, conn: sqlite3.Connection, options: RunOptions
) -> None:
    """이슈 하나를 돌리고 결과를 report 에 넣는다. 종료 코드는 7-cli-spec §4."""
    if options.human != (options.human_minutes is not None):
        message = "--human 과 --minutes <사람이 고친 시간(분)> 은 함께 씁니다"
        usage_error(report, message, "sf run <번호> --human --minutes <분>")
        return
    plan = project.root / DOCS_DIR / "8-plan.md"
    tasks = parse_plan_tasks(plan.read_text(encoding="utf-8")) if plan.is_file() else []
    config = run_config(project)
    adapters = options.make_adapters(project, config)
    ports = RunPorts(SqliteRunRepository(conn), adapters.agent, adapters.workspace,
                     adapters.gate, adapters.pulls, adapters.context, adapters.model,
                     adapters.mock, adapters.test_filter)  # fmt: skip
    run_dir = project.root / RUNS_DIR / report.run_id
    request = RunRequest(project.name, report.run_id, platform.node() or "unknown", run_dir,
                         options.number, options.human, options.max_retry,
                         {t.key: t for t in tasks}, config.profile,
                         options.human_minutes or 0)  # fmt: skip
    report.data["model"] = {
        "name": config.profile.name,
        "quantization": config.profile.quantization,
    }
    report.data["log"] = _relative(project, run_dir) + "/"
    invalidated = check_backend_approval(report, conn, adapters.history, options.clock)
    try:
        outcome = run_issue(ports, request, options.clock)
    except BackendNotApproved as exc:
        usage_error(report, f"{exc} (BR-09)", REAPPROVE)
        return
    except IssueNotRunnable as exc:
        usage_error(report, str(exc), "sf status")
        return
    except UncommittedFiles as exc:
        usage_error(report, f"{exc}: {', '.join(exc.paths)}", "커밋하거나 git stash 한 뒤 sf run")
        return
    if outcome.issue is None:
        _idle(report, outcome, invalidated)
        return
    _report(report, outcome.issue, outcome, options)


def _attempt_lines(issue_line: str, row: dict[str, Any]) -> list[str]:
    author = " (사람 작성)" if row["author"] == "human" else ""
    tail = row["retry"] and f"재시도 {row['retry']}"
    if row["outcome"] == "pass" and "gate" in row["stages"]:
        tail = "[통과]"
    lines = [f"{issue_line:<{_ISSUE_WIDTH}} {row['marks']}{author}  {tail}".rstrip()]
    for failed in row["failed"]:
        metric = f" {failed['metric']}" if failed["metric"] else ""
        lines.append(
            f"      실패: {failed['check_no']} {failed['name']}{metric} — {failed['output']}"
        )
    lines.extend(f"      거른 테스트: {line}" for line in row["rejected_tests"])
    return lines


def _merged_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """통과한 테스트 시도는 다음 구현 시도와 한 줄로 보인다 (WF-F04)."""
    merged: list[dict[str, Any]] = []
    carry = ""
    for row in rows:
        if row["role"] == "test" and row["outcome"] == "pass":
            carry = row["marks"]
            continue
        merged.append({**row, "marks": f"{carry} {row['marks']}".strip()})
        carry = ""
    if carry:
        merged.append({**rows[-1], "marks": carry})
    return merged


def render_run(report: Report, verbose: bool = False) -> str:
    """WF-F04: 첫 줄에 모델, 이슈별 단계 줄, 실패 검사, 판정 줄, 로그 위치, 다음."""
    data = report.data
    first = header(report)
    if "model" in data:
        first += f" · 모델 {data['model']['name']} ({data['model']['quantization']})"
    lines = [first, ""]
    issue_line = data.get("issue", {}).get("line", "")
    rows = _merged_rows(data.get("attempts", []))
    for n, row in enumerate(rows):
        lines.extend(_attempt_lines(issue_line, row))
        if n == len(rows) - 1 and row["outcome"] == "pass" and data.get("pr_number"):
            lines[len(lines) - 1 - len(row["failed"])] += f" PR #{data['pr_number']}"
    for item in report.items:
        lines.append(f"{LABELS[item.verdict]} {item.message}")
        lines.extend(f"      {detail}" for detail in item.detail)
    if "log" in data and rows:
        lines.append(f"로그: {data['log']} (중단: Ctrl+C, 다음 실행에서 이어서 함)")
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)
