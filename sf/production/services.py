"""생산 컨텍스트 유스케이스 (아키텍처 §3.2).

T-13: 실행계획 → 이슈(sf plan), GitHub 맞추기(sf sync), 진행 현황(sf status).
관련: F-05, AC-05.1~05.5, BR-05, F-14.
T-33: 영향 범위 후보만 이슈로 (sf plan --from-impact, F-18, AC-18.2·18.3).
T-10: 모델 호출 한 단계. 서버 중단은 세지 않는 시도로 닫는다 (BR-10, AC-07.1).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sf.production.domain import (
    ISSUE_STATES,
    REWORK_STATE,
    AttemptClose,
    PlanNotApproved,
    PlanTask,
    close_interrupted,
    ensure_can_plan,
    initial_state,
    issue_body,
    issue_labels,
    issue_title,
    parse_plan_tasks,
    sync_action,
)
from sf.production.ports import (
    ChatMessage,
    ChatReply,
    IssueRecord,
    IssueRepository,
    IssueTracker,
    ModelServer,
    ModelServerDown,
    TrackerUnavailable,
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
    rows = [(repo.add_issue(package_id, task, initial_state(task)), task) for task in new]
    created = _publish_all(repo, tracker, rows)
    _record_dependencies(repo, package_id, tasks)
    return PlanResult(created, skipped, len(new) - created, planned)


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


def sync_issues(
    repo: IssueRepository,
    tracker: IssueTracker,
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
