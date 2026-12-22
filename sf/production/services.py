"""생산 컨텍스트 유스케이스 (아키텍처 §3.2).

T-13: 실행계획 → 이슈(sf plan), GitHub 맞추기(sf sync), 진행 현황(sf status).
관련: F-05, AC-05.1~05.5, BR-05, F-14.
T-33: 영향 범위 후보만 이슈로 (sf plan --from-impact, F-18, AC-18.2·18.3).
T-10: 모델 호출 한 단계. 서버 중단은 세지 않는 시도로 닫는다 (BR-10, AC-07.1).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sf.production.bench import (
    BenchCase,
    BenchRow,
    CaseResult,
    bench_prompt,
    bench_rows,
)
from sf.production.domain import (
    ISSUE_STATES,
    REWORK_STATE,
    AttemptClose,
    AttemptRole,
    IssueNotRunnable,
    PlanNotApproved,
    PlanTask,
    RunVerdict,
    UncommittedFiles,
    blocked_fe_count,
    branch_name,
    close_interrupted,
    close_judged,
    counts_as_failure,
    ensure_can_plan,
    ensure_can_start,
    ensure_rerunnable,
    initial_state,
    issue_body,
    issue_labels,
    issue_title,
    parse_plan_tasks,
    ready_issue_ids,
    resumable_issue_ids,
    retry_exhausted,
    stage_failure_counts,
    sync_action,
)
from sf.production.ports import (
    BenchRepository,
    BenchSuite,
    ChatMessage,
    ChatReply,
    CheckOutcome,
    CodingAgent,
    ContextSource,
    GateOutcome,
    GateRequest,
    IssueGate,
    IssueRecord,
    IssueRepository,
    IssueTracker,
    MemoryProbe,
    MockServer,
    MockUnavailable,
    ModelProfile,
    ModelServer,
    ModelServerDown,
    NewAttempt,
    PullRequests,
    RunIssue,
    RunRepository,
    TrackerUnavailable,
    Workspace,
)


@dataclass(frozen=True)
class PlanResult:
    """sf plan 결과. created 는 GitHub 이슈 수(--dry-run 이면 만들 수), local_only 는 번호 없는 행.

    planned 는 이번에 새로 만들(만든) 작업의 "T-xx 제목" 목록이다.
    """

    created: int
    skipped: int
    local_only: int
    planned: tuple[str, ...] = ()


@dataclass(frozen=True)
class SyncResult:
    """sf sync 결과. conflicts 는 GitHub 만 닫힌 작업 번호."""

    created: int
    closed: int
    conflicts: list[str] = field(default_factory=list)
    merged: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class StatusSummary:
    """sf status 기본 화면 내용: 문서 종류별 상태, 영역 → 상태 → 개수."""

    documents: dict[str, str]
    issues: dict[str, dict[str, int]]


def _new_tasks(repo: IssueRepository, package_id: str, tasks: Sequence[PlanTask]) -> list[PlanTask]:
    existing = {record.task_key for record in repo.issues(package_id)}
    return [task for task in tasks if task.key not in existing]


def _publish(tracker: IssueTracker, task: PlanTask) -> int:
    return tracker.create_issue(issue_title(task), issue_body(task), issue_labels(task))


def _record_dependencies(repo: IssueRepository, package_id: str, tasks: Sequence[PlanTask]) -> None:
    ids = {record.task_key: record.id for record in repo.issues(package_id)}
    for task in tasks:
        for key in task.depends:
            if key in ids and key != task.key:
                repo.add_dependency(ids[task.key], ids[key])


def _refresh_waiting(repo: IssueRepository, package_id: str, tasks: Sequence[PlanTask]) -> None:
    """고친 계획을 아직 시작하지 않은 이슈에 옮긴다 (T-22). 시작한 이슈는 그대로 둔다."""
    planned = {task.key: task for task in tasks}
    for record in repo.issues(package_id):
        if record.state == "waiting" and record.task_key in planned:
            repo.replan_issue(record.id, planned[record.task_key])


def _ready_package(repo: IssueRepository, package: str) -> str:
    """실행계획 승인과 최신 명세 점검 통과를 확인하고 패키지 id 를 돌려준다 (BR-05)."""
    package_id = repo.package_id(package)
    if package_id is None:
        raise PlanNotApproved(None)
    plan_status = repo.document_statuses(package_id).get("plan")
    ensure_can_plan(plan_status, repo.latest_check_verdict(package_id))
    return package_id


def _publish_all(
    repo: IssueRepository, tracker: IssueTracker | None, rows: Sequence[tuple[str, PlanTask]]
) -> int:
    """행마다 GitHub 이슈를 만들고 번호를 적는다. 연결이 끊기면 나머지는 번호 없이 둔다."""
    created = 0
    for issue_id, task in rows:
        if tracker is None:
            break
        try:
            repo.set_github_number(issue_id, _publish(tracker, task))
        except TrackerUnavailable:
            break
        created += 1
    return created


def plan_issues(
    repo: IssueRepository,
    tracker: IssueTracker | None,
    package: str,
    plan_text: str,
    dry_run: bool = False,
) -> PlanResult:
    """승인된 실행계획의 작업마다 이슈를 하나씩 만든다. 이미 있는 작업은 건너뛴다.

    tracker 가 없거나 연결이 끊기면 GitHub 번호 없는 행만 만든다(AC-05.4).
    """
    package_id = _ready_package(repo, package)
    tasks = parse_plan_tasks(plan_text)
    new = _new_tasks(repo, package_id, tasks)
    planned = tuple(f"{task.key} {task.title}" for task in new)
    skipped = len(tasks) - len(new)
    if dry_run:
        return PlanResult(len(new), skipped, 0, planned)
    # GitHub 에서 멈춰도 선행 작업이 빠지지 않게 공장 DB 를 한 번에 먼저 쓴다 (T-22)
    with repo.transaction():
        _refresh_waiting(repo, package_id, tasks)
        rows = [(repo.add_issue(package_id, task, initial_state(task)), task) for task in new]
        _record_dependencies(repo, package_id, tasks)
    created = _publish_all(repo, tracker, rows)
    return PlanResult(created, skipped, len(new) - created, planned)


def open_followup_issue(
    repo: IssueRepository, tracker: IssueTracker | None, package: str, task: PlanTask
) -> tuple[str, str]:
    """승인 확인 목록의 실패 항목을 새 이슈로 만든다 (AC-09.6). 준비 상태로 바로 돌 수 있다.

    (issue id, 표시) 를 돌려준다. 표시는 GitHub 번호(#n), 연결이 끊기면 작업 키.
    """
    package_id = repo.package_id(package)
    if package_id is None:
        raise PlanNotApproved(None)
    issue_id = repo.add_issue(package_id, task, "ready")
    if tracker is None:
        return issue_id, task.key
    try:
        number = _publish(tracker, task)
    except TrackerUnavailable:
        return issue_id, task.key
    repo.set_github_number(issue_id, number)
    return issue_id, f"#{number}"


def plan_from_impact(
    repo: IssueRepository,
    tracker: IssueTracker | None,
    package: str,
    plan_text: str,
    task_keys: Sequence[str],
) -> PlanResult:
    """영향 범위 후보 작업만 다시 이슈로 만든다. 후보가 아닌 이슈는 건드리지 않는다 (AC-18.2).

    issue 행이 있으면 번호를 비우고 대기로 되돌린 뒤 새 이슈 번호를, 없으면 새 행을 만든다.
    tracker 가 없거나 연결이 끊기면 번호 없는 행으로 남긴다 (AC-18.3). 조건은 plan_issues 와 같다.
    """
    package_id = _ready_package(repo, package)
    tasks = parse_plan_tasks(plan_text)
    wanted = set(task_keys)
    targets = [task for task in tasks if task.key in wanted]
    existing = {record.task_key: record.id for record in repo.issues(package_id)}
    rows: list[tuple[str, PlanTask]] = []
    for task in targets:
        issue_id = existing.get(task.key)
        if issue_id is None:
            issue_id = repo.add_issue(package_id, task, REWORK_STATE)
        else:
            repo.reopen_issue(issue_id, REWORK_STATE)
        rows.append((issue_id, task))
    created = _publish_all(repo, tracker, rows)
    _record_dependencies(repo, package_id, targets)
    planned = tuple(f"{task.key} {task.title}" for task in targets)
    return PlanResult(created, len(tasks) - len(targets), len(targets) - created, planned)


def _task_of(record: IssueRecord, tasks: dict[str, PlanTask]) -> PlanTask:
    """실행계획에서 찾으면 그 작업, 없으면 DB 기록만으로 만든 작업."""
    if record.task_key in tasks:
        return tasks[record.task_key]
    done = record.state == "done"
    return PlanTask(record.task_key, record.title, record.area, "", (), (), (), done)


def _sync_one(tracker: IssueTracker, state: str, number: int) -> str:
    action = sync_action(state, tracker.issue_state(number))
    if action == "close":
        tracker.close_issue(number)
    return action


def mark_merged(repo: IssueRepository, package: str, merged: Callable[[str], bool]) -> list[str]:
    """검토 대기 이슈 중 브랜치가 main 에 병합된 것을 완료로 바꾼다 (도메인정의서 §4.1, BR-12)."""
    package_id = repo.package_id(package)
    if package_id is None:
        return []
    done = []
    for record in repo.issues(package_id):
        if record.state == "review" and record.branch and merged(record.branch):
            repo.mark_done(record.id)
            done.append(record.task_key)
    return done


def sync_issues(
    repo: IssueRepository,
    tracker: IssueTracker | None,
    package: str,
    now: datetime,
    plan_text: str = "",
) -> SyncResult:
    """공장 DB 를 기준으로 GitHub 이슈를 맞춘다. 여러 번 돌려도 결과가 같다 (AC-05.5).

    번호 없는 행은 이슈를 만들고, DB 가 완료인데 열린 이슈는 닫고,
    GitHub 만 닫힌 이슈는 DB 를 바꾸지 않고 충돌로 돌려준다. TrackerUnavailable 은 올린다.
    """
    package_id = repo.package_id(package)
    if package_id is None:
        return SyncResult(0, 0, [])
    if tracker is None:  # 원격 없는 프로젝트: GitHub 단계 없음
        return SyncResult(0, 0, [])
    tasks = {task.key: task for task in parse_plan_tasks(plan_text)}
    created = closed = 0
    conflicts: list[str] = []
    for record in repo.issues(package_id):
        if record.github_number is None:
            repo.set_github_number(record.id, _publish(tracker, _task_of(record, tasks)))
            created += 1
        else:
            action = _sync_one(tracker, record.state, record.github_number)
            closed += int(action == "close")
            if action == "conflict":
                conflicts.append(record.task_key)
        repo.set_synced_at(record.id, now)
    return SyncResult(created, closed, sorted(conflicts))


def status_summary(repo: IssueRepository, package: str) -> StatusSummary:
    """GitHub 없이 공장 DB 만으로 문서 상태와 영역별·상태별 이슈 수를 모은다 (AC-05.4, F-14)."""
    package_id = repo.package_id(package)
    if package_id is None:
        return StatusSummary({}, {})
    issues: dict[str, dict[str, int]] = {}
    for record in repo.issues(package_id):
        counts = issues.setdefault(record.area, dict.fromkeys(ISSUE_STATES, 0))
        counts[record.state] = counts.get(record.state, 0) + 1
    return StatusSummary(repo.document_statuses(package_id), issues)


@dataclass(frozen=True)
class ModelStep:
    """모델 호출 한 단계의 결과. 서버가 죽으면 reply 없이 close(세지 않는 중단)와 사유가 있다."""

    reply: ChatReply | None
    close: AttemptClose | None = None
    reason: str | None = None


def ask_model(server: ModelServer, messages: Sequence[ChatMessage], max_tokens: int) -> ModelStep:
    """모델에 묻는다. 서버 중단은 재시도 횟수에 넣지 않는 시도로 닫는다 (BR-10, AC-07.1)."""
    try:
        return ModelStep(reply=server.chat(messages, max_tokens))
    except ModelServerDown as exc:
        return ModelStep(reply=None, close=close_interrupted(), reason=str(exc))


# ---------------------------------------------------------------- T-14 이슈 실행 루프

PROMPT_VERSION = "t22-v2"
# 사람 시도의 기록 형식. 이 값이 있으면 started_at 이 고치기 시작한 시각이다 (T-22).
HUMAN_RECORD_VERSION = "human-t22"


def _utc_now() -> datetime:
    return datetime.now(UTC)


PLAN_MAX_TOKENS = 8192  # Qwen3.6 은 생각 과정이 먼저 나와 2048 이면 계획이 빈다 (T-21 시범)
_FAILURE_TAIL = 40


# 테스트 파일(경로 → 본문)에서 거를 것을 한 줄씩 돌려준다 (T-22)
TestFilter = Callable[[Mapping[str, str]], tuple[str, ...]]


def _keep_all(files: Mapping[str, str]) -> tuple[str, ...]:
    return ()


@dataclass(frozen=True)
class RunPorts:
    """sf run 이 쓰는 바깥 경계."""

    repo: RunRepository
    agent: CodingAgent
    workspace: Workspace
    gate: IssueGate
    pulls: PullRequests
    context: ContextSource
    model: ModelServer
    mock: MockServer | None = None  # fe 이슈에서만 띄운다 (T-25)
    test_filter: TestFilter = _keep_all  # 커밋 전 테스트 거르기 (T-22)


@dataclass(frozen=True)
class RunRequest:
    """sf run 인자와 실행 값. tasks 는 실행계획 작업(관련 ID·완료 조건)을 번호로 찾는 표."""

    package: str
    run_key: str
    device: str
    run_dir: Path
    number: int | str | None  # GitHub 번호, 또는 원격 없는 프로젝트의 작업 번호(T-01)
    human: bool
    max_retry: int
    tasks: Mapping[str, PlanTask]
    profile: ModelProfile
    human_minutes: int = 0  # 사람이 고치는 데 쓴 시간 (T-22)


@dataclass(frozen=True)
class AttemptReport:
    """시도 하나의 화면용 요약."""

    seq: int
    role: str
    author: str
    outcome: str
    stages: tuple[str, ...]
    failed_checks: tuple[CheckOutcome, ...] = ()
    changed_tests: tuple[str, ...] = ()  # 사람 예외로 통과한 테스트 변경 (SC-03.E1a)
    rejected_tests: tuple[str, ...] = ()  # 커밋 전에 거른 테스트와 까닭 (T-22)


@dataclass(frozen=True)
class SetAside:
    """공장이 작업 폴더에서 치워 둔 파일. label 은 되살릴 때 찾는 이름이다 (T-22)."""

    label: str
    paths: tuple[str, ...]


@dataclass
class RunOutcome:
    """sf run 한 번의 결과."""

    issue: RunIssue | None
    verdict: RunVerdict
    attempts: list[AttemptReport] = field(default_factory=list)
    pr_number: int | None = None
    pr_error: str | None = None
    retries: int = 0  # 두 단계 실패 합계 = issue.retry_count (BR-10)
    # 단계(test·implement)별 세는 에이전트 실패 수. 이어서 하면 지난 시도부터 잇는다
    # (BR-10 단계별, T-22)
    stage_failures: dict[str, int] = field(default_factory=dict)
    blocked_fe: int = 0
    mock_url: str | None = None
    mock_error: str | None = None
    branch: str | None = None  # PR 없이 검토 대기로 둔 브랜치 (원격 없는 프로젝트)
    set_aside: list[SetAside] = field(default_factory=list)  # 치운 파일은 늘 알린다 (T-22)


def _branch_of(issue: RunIssue) -> str:
    number = issue.github_number
    return branch_name(number) if number else f"feature-{issue.task_key}"


@dataclass
class _IssueRun:
    """한 이슈를 도는 동안의 상태: 포트, 요청, 실행 id, 로그 폴더, 시계, 계획."""

    ports: RunPorts
    request: RunRequest
    issue: RunIssue
    run_id: str
    clock: Callable[[], datetime]
    outcome: RunOutcome
    plan: str = ""
    test_commit: str | None = None
    rejected_tests: tuple[str, ...] = ()

    @property
    def mock_note(self) -> str:
        """fe 이슈에 붙이는 목 서버·통합 가이드 안내 (F-13). 목 서버가 없으면 빈 문자열."""
        url = self.outcome.mock_url
        if url is None:
            return ""
        return (f"\n백엔드 API 목 서버: {url} (docs/7-swagger.json 예시 응답). "
                f"화면 개발 규칙은 docs/frontend-integration.md 를 따른다.\n")  # fmt: skip

    @property
    def label(self) -> str:
        return str(self.issue.github_number or self.issue.task_key)

    @property
    def branch(self) -> str:
        return _branch_of(self.issue)

    @property
    def issue_dir(self) -> Path:
        return self.request.run_dir / self.label

    @property
    def task(self) -> PlanTask | None:
        return self.request.tasks.get(self.issue.task_key)

    def now(self) -> str:
        return self.clock().isoformat()


class _Attempt:
    """시도 하나: attempt 행과 attempt-<n>/ 폴더, 단계 기록 (stages.jsonl)."""

    def __init__(self, run: _IssueRun, role: AttemptRole, author: str) -> None:
        human = author == "human"
        spent = timedelta(minutes=run.request.human_minutes if human else 0)
        started = (run.clock() - spent).isoformat()
        repo = run.ports.repo
        self.run = run
        self.role = role
        self.author = author
        self.seq = 1 + max((a.seq for a in repo.attempts(run.issue.id)), default=0)
        self.dir = run.issue_dir / f"attempt-{self.seq}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.stages: list[str] = []
        self.failed: tuple[CheckOutcome, ...] = ()
        self.changed_tests: tuple[str, ...] = ()
        self.rejected_tests: tuple[str, ...] = ()
        profile = None if human else repo.profile_id(run.request.profile, run.now())
        prompt, response = (self.dir / f"{role}-prompt.md", self.dir / f"{role}-response.md")
        self.prompt_path, self.response_path = prompt, response
        with repo.transaction():
            self.id = repo.add_attempt(
                NewAttempt(run.issue.id, self.seq, role, author, profile,
                           HUMAN_RECORD_VERSION if human else PROMPT_VERSION,
                           str(prompt), str(response), started)
            )  # fmt: skip

    def stage(self, name: str, path: Path | None = None) -> None:
        self.stages.append(name)
        line = {"stage": name, "seq": self.seq, "role": self.role, "at": self.run.now(),
                "path": str(path) if path else None}  # fmt: skip
        with (self.run.issue_dir / "stages.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(line, ensure_ascii=False) + "\n")

    def close(self, close: AttemptClose) -> None:
        repo = self.run.ports.repo
        if counts_as_failure(close):
            self.run.outcome.retries += 1
            if self.author == "agent":  # 단계별 상한은 에이전트 시도만 센다 (BR-10 단계별, T-22)
                stages = self.run.outcome.stage_failures
                stages[self.role] = stages.get(self.role, 0) + 1
        with repo.transaction():
            repo.close_attempt(self.id, close, self.run.now())
            repo.set_issue(self.run.issue.id, "in_progress", self.run.outcome.retries,
                           self.run.branch)  # fmt: skip
        self.run.outcome.attempts.append(
            AttemptReport(self.seq, self.role, self.author, close.outcome, tuple(self.stages),
                          self.failed, self.changed_tests, self.rejected_tests)
        )  # fmt: skip


def _test_passed(repo: RunRepository, issue_id: str) -> bool:
    """이어서 하기: 테스트 시도가 이미 통과했으면 구현부터 한다."""
    return any(
        a.role == "test" and a.close is not None and a.close.outcome == "pass"
        for a in repo.attempts(issue_id)
    )


def _prior_stage_failures(repo: RunRepository, issue_id: str) -> dict[str, int]:
    """이어서 하기: 저장소의 지난 시도에서 단계별 에이전트 실패 수 (BR-10 단계별, T-22)."""
    return stage_failure_counts((a.role, a.author, a.close) for a in repo.attempts(issue_id))


def _conditions(task: PlanTask | None) -> str:
    if task is None:
        return "- (실행계획에서 찾지 못함)"
    return "\n".join(f"- {c}" for c in task.conditions) or "- (완료 조건 없음)"


def _work(task: PlanTask | None) -> str:
    """실행계획의 `작업:` 줄. 다룰 파일과 주소가 적혀 있다 (T-22)."""
    return f"작업: {task.work}\n\n" if task and task.work else ""


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _plan_messages(run: _IssueRun, context: str) -> list[ChatMessage]:
    return [
        ChatMessage(
            "system", "너는 이슈 하나의 작업 계획을 짧은 번호 목록으로 쓴다. 코드는 쓰지 않는다."
        ),
        ChatMessage(
            "user",
            f"이슈: {run.issue.title}\n\n{_work(run.task)}완료 조건:\n{_conditions(run.task)}\n\n"
            f"관련 문서:\n{context}",
        ),
    ]


def _context(run: _IssueRun, keys: Sequence[str]) -> str:
    """에이전트에 넘길 문서. 화면 이슈는 와이어프레임 해당 부분과 통합 가이드만이다 (T-22)."""
    source = run.ports.context
    return source.screen(keys) if run.issue.area == "fe" else source.excerpt(keys)


def _rejected_note(run: _IssueRun) -> str:
    if not run.rejected_tests:
        return ""
    listed = "\n".join(f"- {line}" for line in run.rejected_tests)
    return f"\n지난번 시도가 아래 까닭으로 걸러졌다. 고쳐라:\n{listed}\n"


def _test_prompt(run: _IssueRun, context: str) -> str:
    return (
        f"이슈 #{run.label} {run.issue.title} 의 테스트만 작성하라. 구현 코드는 쓰지 않는다.\n"
        f"`backend/apps/<앱>/tests/` 아래 test_*.py 만 만들거나 고친다. 다른 파일은 치워진다.\n"
        f"서버를 띄우지 말고 Django 테스트 클라이언트로 확인하라.\n"
        f"완료 조건마다 구현 전에는 실패하고 구현하면 통과하는 테스트가 하나 이상 있어야 한다.\n"
        f"늘 실패하는 자리표시 테스트와 명세에 없는 API 주소·필드는 쓰지 마라.\n"
        f"테스트 파일 docstring 에 {run.issue.task_key} 와 관련 ID 를 적어라 (추적성 검사 11).\n\n"
        f"완료 조건:\n{_conditions(run.task)}\n\n"
        f"아래는 다음 단계에서 구현할 내용이다. 지금 만들지 말고 확인할 것만 참고하라.\n"
        f"{_work(run.task)}구현 계획:\n{run.plan}\n\n"
        f"관련 문서:\n{context}\n{run.mock_note}{_rejected_note(run)}"
    )


def _implement_prompt(run: _IssueRun, context: str, failures: str) -> str:
    retry = f"\n지난 관문 실패 출력:\n{failures}\n" if failures else ""
    return (
        f"이슈 #{run.label} {run.issue.title} 를 구현하라. 이미 커밋된 테스트를 모두 통과시켜라.\n"
        f"테스트를 고치지 말고, 지우거나 건너뛰지도 마라 (BR-21).\n\n"
        f"{_work(run.task)}완료 조건:\n{_conditions(run.task)}\n\n계획:\n{run.plan}\n\n"
        f"관련 문서:\n{context}\n{run.mock_note}{retry}"
    )


def _failure_text(checks: Sequence[CheckOutcome]) -> str:
    """재시도 프롬프트에 붙일 실패 검사 이름과 원본 출력 끝부분 (SC-03.1)."""
    parts = []
    for check in checks:
        path = Path(check.output_path)
        tail = (
            path.read_text(encoding="utf-8").splitlines()[-_FAILURE_TAIL:] if path.is_file() else []
        )
        parts.append(
            f"[검사 {check.check_no} {check.name}] {check.metric or ''}\n" + "\n".join(tail)
        )
    return "\n\n".join(parts)


def _test_attempt(run: _IssueRun, keys: Sequence[str]) -> str | None:
    """브랜치 → 문서 부분 → 계획 → 테스트 작성. 통과하면 문서 부분을 돌려준다."""
    attempt = _Attempt(run, "test", "agent")
    run.ports.workspace.start_branch(run.branch)
    attempt.stage("branch")
    context = _context(run, keys)
    attempt.stage("extract", _write(attempt.dir / "context.md", context))
    try:
        reply = run.ports.model.chat(_plan_messages(run, context), PLAN_MAX_TOKENS)
        run.plan = reply.content
        attempt.stage("plan", _write(attempt.dir / "plan.md", run.plan))
        result = run.ports.agent.run(
            "test",
            _write(attempt.prompt_path, _test_prompt(run, context)).read_text(encoding="utf-8"),
            attempt.response_path,
        )
    except ModelServerDown:
        attempt.close(close_interrupted())
        return None
    attempt.stage("test", attempt.response_path)
    run.rejected_tests = _reject_drafts(run, attempt.seq)
    if run.rejected_tests:
        attempt.rejected_tests = run.rejected_tests
        listed = "\n".join(run.rejected_tests) + "\n"
        attempt.stage("filter", _write(attempt.dir / "rejected-tests.txt", listed))
    usable = result.ok and not run.rejected_tests
    run.test_commit = run.ports.workspace.commit_all(_test_message(run)) if usable else None
    committed = run.test_commit is not None
    attempt.close(close_judged(committed))
    return context if committed else ""


def _note_aside(run: _IssueRun, label: str, paths: tuple[str, ...]) -> tuple[str, ...]:
    if paths:
        run.outcome.set_aside.append(SetAside(label, paths))
    return paths


def _reject_drafts(run: _IssueRun, seq: int) -> tuple[str, ...]:
    """구현 파일은 치워 두고 테스트만 거른다. 테스트가 하나도 없으면 그것이 까닭이다 (T-22)."""
    workspace = run.ports.workspace
    label = f"sf {run.label} 시도 {seq}: 테스트 단계에서 쓴 구현"
    moved = _note_aside(run, label, workspace.set_aside_code(label))
    drafts = workspace.pending_tests()
    if any(Path(path).name != "__init__.py" for path in drafts):
        return run.ports.test_filter(drafts)
    wrote = f" 구현 파일만 고쳤다: {', '.join(moved)}" if moved else ""
    return (f"테스트 파일(test_*.py)을 하나도 쓰지 않았다.{wrote}",)


def _test_message(run: _IssueRun) -> str:
    return f"#{run.label} 테스트 작성"


def _gate(run: _IssueRun, attempt: _Attempt) -> GateOutcome:
    """이슈 관문. 테스트 보호의 기준은 테스트 작성 커밋이다 (BR-21, SC-03.2)."""
    base = run.test_commit or run.ports.workspace.find_commit(_test_message(run))
    task = run.task
    related = (run.issue.task_key, *(task.related if task else ()))
    gate = run.ports.gate.check(
        attempt.dir / "gate", GateRequest(base, related, human=attempt.author == "human")
    )
    attempt.failed = gate.failed
    attempt.changed_tests = gate.changed_tests
    attempt.stage("gate", attempt.dir / "gate")
    repo = run.ports.repo
    with repo.transaction():
        repo.add_gate(run.run_id, attempt.id, run.ports.workspace.head(), gate, run.now())
    return gate


def _changed_tests_text(changed: tuple[str, ...]) -> str:
    """PR 에 싣는 바뀐 테스트 목록. 에이전트가 바꾼 것도 섞일 수 있어 검토자가 본다 (SC-03.E1a)."""
    if not changed:
        return ""
    listed = "\n".join(f"- {line}" for line in changed)
    return f"\n## 테스트 작성 뒤 바뀐 테스트 (검토 필요)\n\n{listed}\n"


def _open_pr(run: _IssueRun, attempt: _Attempt) -> None:
    task = run.task
    related = ", ".join(task.related) if task else ""
    author = "사람 작성" if attempt.author == "human" else "에이전트"
    body = (
        f"Closes #{run.label}\n\n관련: {related or '없음'}\n\n"
        f"공장 실행 {run.request.run_key}, 시도 {attempt.seq}회째 ({author}).\n"
        "공장은 PR 을 열기만 하고 병합하지 않는다 (BR-12).\n"
        f"{_changed_tests_text(attempt.changed_tests)}"
    )
    title = f"#{run.label} [{run.issue.area.upper()}] {run.issue.task_key} {run.issue.title}"
    if not run.ports.workspace.has_remote():
        _local_review(run, attempt)
        return
    try:
        run.ports.workspace.push(run.branch)
        number = run.ports.pulls.open_pr(run.branch, title, body)
    except TrackerUnavailable as exc:
        run.outcome.pr_error = (str(exc).strip().splitlines() or [""])[0]
        run.outcome.verdict = "fail"
        return
    attempt.stage("pr")
    repo = run.ports.repo
    with repo.transaction():
        repo.set_issue(run.issue.id, "review", run.outcome.retries, run.branch)
        repo.set_pr(run.issue.id, number)
    run.outcome.pr_number = number
    run.outcome.verdict = "pass"


def _local_review(run: _IssueRun, attempt: _Attempt) -> None:
    """원격이 없는 프로젝트: PR 없이 브랜치를 검토 대기로 둔다. 병합은 사람이 한다 (BR-12)."""
    attempt.stage("pr")
    with run.ports.repo.transaction():
        run.ports.repo.set_issue(run.issue.id, "review", run.outcome.retries, run.branch)
    run.outcome.branch = run.branch
    run.outcome.verdict = "pass"


def _implement_attempt(run: _IssueRun, context: str, failures: str) -> GateOutcome | None:
    """구현 → 관문. 서버가 죽으면 None."""
    attempt = _Attempt(run, "implement", "agent")
    if not run.outcome.attempts or run.outcome.attempts[-1].role != "test":
        run.ports.workspace.start_branch(run.branch)
        attempt.stage("branch")
    prompt = _write(attempt.prompt_path, _implement_prompt(run, context, failures))
    try:
        run.ports.agent.run("implement", prompt.read_text(encoding="utf-8"), attempt.response_path)
    except ModelServerDown:
        attempt.close(close_interrupted())
        return None
    attempt.stage("implement", attempt.response_path)
    run.ports.workspace.commit_all(f"#{run.label} 구현 (시도 {attempt.seq})")
    gate = _gate(run, attempt)
    attempt.close(close_judged(gate.passed))
    if gate.passed:
        _open_pr(run, attempt)
    return gate


def _set_state(run: _IssueRun, state: str) -> None:
    repo = run.ports.repo
    with repo.transaction():
        repo.set_issue(run.issue.id, state, run.outcome.retries, run.branch)


def _agent_loop(run: _IssueRun) -> None:
    """테스트 시도(통과 전까지) → 구현 시도. 지금 단계의 세는 실패가 상한에 이르면 사람 필요.

    BR-10 단계별(T-22): 테스트 단계는 test 실패 수, 구현 단계는 implement 실패 수로 상한을
    따로 판단한다. 이슈에 저장하는 retries 는 두 단계 합계 그대로다.
    """
    repo, limit = run.ports.repo, run.request.max_retry
    task = run.task
    keys = (run.issue.task_key, *(task.related if task else ()))
    context, failures = "", ""
    while True:
        testing = not _test_passed(repo, run.issue.id)
        stage = "test" if testing else "implement"
        if retry_exhausted(run.outcome.stage_failures.get(stage, 0), limit):
            break
        if testing:
            written = _test_attempt(run, keys)
            if written is None:
                run.outcome.verdict = "aborted"
                return
            context = written
            continue
        context = context or _context(run, keys)
        gate = _implement_attempt(run, context, failures)
        if gate is None:
            run.outcome.verdict = "aborted"
            return
        if gate.passed:
            return
        failures = _failure_text(gate.failed)
    run.outcome.verdict = "needs_human"
    # 거른 초안이 남으면 다음 이슈 브랜치로 따라가 그 이슈까지 실패시킨다 (T-22)
    label = f"sf {run.label} {run.request.run_key}: 사람 필요로 끝날 때 남은 파일"
    _note_aside(run, label, run.ports.workspace.set_aside_all(label))


def _human_attempt(run: _IssueRun) -> None:
    """사람이 고친 커밋을 같은 관문에 올린다. author=human (AC-06.6, BR-23)."""
    attempt = _Attempt(run, "implement", "human")
    spent = f"고친 시간 {run.request.human_minutes}분"
    head = run.ports.workspace.head()
    _write(attempt.prompt_path, f"사람 작성 커밋 {head} 을 관문에 올림 ({spent})\n")
    _write(attempt.response_path, "")
    gate = _gate(run, attempt)
    attempt.close(close_judged(gate.passed))
    if gate.passed:
        _open_pr(run, attempt)
        return
    run.outcome.verdict = "fail"
    _set_state(run, "needs_human")


def _select(repo: RunRepository, request: RunRequest, outcome: RunOutcome) -> RunIssue | None:
    """번호가 있으면 그 이슈, 없으면 끊긴 이슈를 먼저 잇고 다음은 준비된 첫 이슈."""
    package_id = repo.package_id(request.package)
    issues = repo.run_issues(package_id) if package_id else []
    approved = repo.backend_approved()
    if request.number is not None:
        found = next((i for i in issues if request.number in (i.github_number, i.task_key)), None)
        if found is None:
            raise IssueNotRunnable(request.number, None)
        ensure_rerunnable(request.number, found.state)
        ensure_can_start(found.area, approved)
        return found
    deps = repo.dependencies(package_id or "")
    outcome.blocked_fe = blocked_fe_count(issues, deps, approved)
    order = [*resumable_issue_ids(issues, approved), *ready_issue_ids(issues, deps, approved)]
    return next((i for i in issues if order and i.id == order[0]), None)


def run_issue(
    ports: RunPorts, request: RunRequest, clock: Callable[[], datetime] = _utc_now
) -> RunOutcome:
    """이슈 하나를 브랜치 → 문서 부분 → 계획 → 테스트 → 구현 → 관문 → PR 로 돈다 (F-06).

    fe 이슈는 backend 승인이 유효해야 시작한다(BackendNotApproved). 끝난 이슈는 IssueNotRunnable.
    다른 브랜치에 커밋하지 않은 파일이 있으면 시작하지 않는다(UncommittedFiles).
    """
    repo = ports.repo
    outcome = RunOutcome(None, "idle")
    issue = _select(repo, request, outcome)
    if issue is None:
        return outcome
    if not request.human and (left := ports.workspace.uncommitted_elsewhere(_branch_of(issue))):
        raise UncommittedFiles(left)
    outcome.issue = issue
    with repo.transaction():
        run_id = repo.start_run(request.run_key, request.device, clock().isoformat())
    run = _IssueRun(ports, request, issue, run_id, clock, outcome)
    run.issue_dir.mkdir(parents=True, exist_ok=True)
    # 사람 필요에서 다시 돌리면 시도 횟수를 처음부터 센다 (도메인정의서 §4.1, BR-23).
    # 아니면 지난 시도의 단계별 실패를 이어 센다 (BR-10 단계별, T-22)
    fresh = issue.state == "needs_human"
    outcome.retries = 0 if fresh else issue.retry_count
    outcome.stage_failures = {} if fresh else _prior_stage_failures(repo, issue.id)
    _set_state(run, "in_progress")
    mock = ports.mock if issue.area == "fe" and not request.human else None
    _start_mock(run, mock)
    try:
        if request.human:
            _human_attempt(run)
        else:
            _agent_loop(run)
    finally:
        if run.outcome.mock_url is not None and mock is not None:
            mock.stop()
    if outcome.verdict == "needs_human":
        _set_state(run, "needs_human")
    with repo.transaction():
        repo.finish_run(run_id, clock().isoformat(), _run_verdict(outcome.verdict))
    return outcome


def _start_mock(run: _IssueRun, mock: MockServer | None) -> None:
    """fe 이슈면 스웨거 목 서버를 띄운다 (F-13). 못 띄우면 이유만 남기고 계속한다."""
    if mock is None:
        return
    try:
        run.outcome.mock_url = mock.start(run.issue_dir / "mock-server.log")
    except MockUnavailable as exc:
        run.outcome.mock_error = str(exc)


def _run_verdict(verdict: RunVerdict) -> str:
    """run.verdict 는 pass·fail·needs_human 세 값이다. 끊김·대기 없음은 fail 로 남긴다."""
    return verdict if verdict in ("pass", "needs_human") else "fail"


# ---------------------------------------------------------------- T-20 자체 평가 세트


@dataclass(frozen=True)
class BenchPorts:
    repo: BenchRepository
    suite: BenchSuite
    make_agent: Callable[[str, Path], CodingAgent]  # (모델, 작업 폴더) → 에이전트
    memory: MemoryProbe


@dataclass(frozen=True)
class BenchRequest:
    suite: str
    run_key: str
    device: str
    work_dir: Path  # .sf/runs/<RUN-ID>/bench
    models: tuple[str, ...]
    prompts: Mapping[str, str]  # 프롬프트 이름 → 템플릿
    max_retry: int = 3  # BR-10 기본 상한과 같다


@dataclass(frozen=True)
class BenchOutcome:
    results: tuple[CaseResult, ...]
    rows: tuple[BenchRow, ...]


def _bench_case(ports: BenchPorts, request: BenchRequest, case: BenchCase,
                clock: Callable[[], datetime]) -> CaseResult:  # fmt: skip
    """조합 하나: 준비 → (에이전트 → 보이는 테스트) 반복 → 정답 채점."""
    folder = request.work_dir / case.model.replace("/", "_") / case.prompt / case.package
    workspace = folder / "work"
    task = ports.suite.prepare(case.package, workspace)
    agent = ports.make_agent(case.model, workspace)
    started = clock()
    ports.memory.start()
    feedback, attempts, error = "", 0, None
    try:
        for attempts in range(1, request.max_retry + 1):  # noqa: B007
            prompt = bench_prompt(request.prompts[case.prompt], task, feedback)
            agent.run("implement", prompt, folder / f"attempt-{attempts}.md")
            visible = ports.suite.visible(workspace)
            if visible.ok or visible.total == 0:  # 보이는 테스트가 없으면 한 번만 시도
                break
            feedback = visible.output
    except ModelServerDown as exc:
        error = f"모델 서버 중단: {exc}"
    peak = ports.memory.stop()
    seconds = (clock() - started).total_seconds()
    if error is not None:
        return CaseResult(case, 0, 0, attempts, seconds, peak, error)
    graded = ports.suite.grade(case.package, workspace, folder / "grade")
    note = None if graded.total else "정답 테스트를 돌리지 못함"
    return CaseResult(case, graded.passed, graded.total, attempts, seconds, peak, note)


def run_bench(ports: BenchPorts, request: BenchRequest,
              clock: Callable[[], datetime]) -> BenchOutcome:  # fmt: skip
    """모델·프롬프트·패키지 조합을 모두 돌린다 (T-20, F-12, AC-12.1~12.2)."""
    with ports.repo.transaction():
        run_id = ports.repo.start_bench_run(request.run_key, request.device, clock().isoformat())
    results = tuple(
        _bench_case(ports, request, BenchCase(model, prompt, package), clock)
        for model in request.models
        for prompt in request.prompts
        for package in ports.suite.packages()
    )
    verdict = "pass" if results and all(r.passed for r in results) else "fail"
    with ports.repo.transaction():
        ports.repo.finish_run(run_id, clock().isoformat(), verdict)
    return BenchOutcome(results, tuple(bench_rows(results)))
