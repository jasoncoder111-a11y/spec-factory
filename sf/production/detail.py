"""이슈 상세 규칙 (T-32, F-14, AC-14.2, WF-F06, SC-03.4).

`sf status <번호>`가 보여 줄 이슈 정보·관련 ID·시도별 실패 검사·멈춘 후행 이슈를 모은다.
공장 DB 만 읽는다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sf.production.domain import PlanTask
from sf.production.ports import AttemptTime, AttemptTrace, DetailIssue, IssueDetailRepository


class IssueNotFound(Exception):
    """그 번호(또는 작업 번호)의 이슈가 공장 DB 에 없다 (7-cli-spec 종료 3)."""

    def __init__(self, key: str) -> None:
        super().__init__(f"이슈를 찾을 수 없습니다: {key}")
        self.key = key


@dataclass(frozen=True)
class IssueDetail:
    """이슈 하나의 상세: 이슈, 관련 ID, 시도들, 멈춘 후행 이슈 표시."""

    issue: DetailIssue
    related: tuple[str, ...]
    attempts: tuple[AttemptTrace, ...]
    blocked: tuple[str, ...]


def issue_label(issue: DetailIssue) -> str:
    """화면·기록 폴더에 쓰는 이슈 표시. GitHub 번호가 없으면 작업 번호 (로컬 프로젝트)."""
    return str(issue.github_number) if issue.github_number else issue.task_key


def find_issue(issues: Sequence[DetailIssue], key: str) -> DetailIssue | None:
    """숫자면 GitHub 번호, 아니면 작업 번호(T-xx)로 찾는다."""
    for issue in issues:
        if key.isdigit() and issue.github_number == int(key):
            return issue
        if issue.task_key == key:
            return issue
    return None


def issue_detail(
    repo: IssueDetailRepository, package: str, key: str, tasks: Mapping[str, PlanTask]
) -> IssueDetail:
    """이슈를 찾아 관련 ID(실행계획)·시도·대기 중인 후행 이슈를 모은다."""
    package_id = repo.package_id(package)
    issue = None if package_id is None else find_issue(repo.detail_issues(package_id), key)
    if issue is None:
        raise IssueNotFound(key)
    task = tasks.get(issue.task_key)
    blocked = tuple(issue_label(d) for d in repo.dependents(issue.id) if d.state == "waiting")
    return IssueDetail(
        issue, task.related if task else (), tuple(repo.attempt_traces(issue.id)), blocked
    )


@dataclass(frozen=True)
class IssueTime:
    """이슈 하나에 든 시간(초). 사람 시간을 적지 않은 시도가 있으면 unrecorded 로 센다 (T-22)."""

    issue: DetailIssue
    agent_attempts: int
    agent_seconds: float
    human_attempts: int
    human_seconds: float
    unrecorded: int


def _seconds(attempt: AttemptTime) -> float:
    """끝나지 않은(끊긴) 시도는 끝 시각을 몰라 0 으로 본다."""
    if attempt.ended_at is None:
        return 0.0
    start, end = (datetime.fromisoformat(t) for t in (attempt.started_at, attempt.ended_at))
    return (end - start).total_seconds()


def issue_times(repo: IssueDetailRepository, package: str) -> tuple[IssueTime, ...]:
    """시도가 있는 이슈마다 에이전트와 사람의 시간을 모은다 (T-22, 8-plan §8.1)."""
    package_id = repo.package_id(package)
    if package_id is None:
        return ()
    attempts = repo.attempt_times(package_id)
    rows = []
    for issue in repo.detail_issues(package_id):
        own = [a for a in attempts if a.issue_id == issue.id]
        agent = [a for a in own if a.author == "agent"]
        human = [a for a in own if a.author == "human"]
        timed = [a for a in human if a.record_version is not None]
        if own:
            rows.append(
                IssueTime(issue, len(agent), sum(map(_seconds, agent)), len(human),
                          sum(map(_seconds, timed)), len(human) - len(timed))
            )  # fmt: skip
    return tuple(rows)


def detail_next_step(issue: DetailIssue) -> str:
    """상태별 다음 할 일 (WF-F06 마지막 줄)."""
    run = f"sf run {issue.github_number}" if issue.github_number else "sf run"
    steps = {
        "needs_human": (
            f"명세를 고치면 sf approve <문서> 후 {run} · "
            f"코드를 직접 고치면 커밋 후 {run} --human --minutes <분>"
        ),
        "review": "PR 을 검토·병합한 뒤 sf sync",
        "waiting": "선행 이슈가 끝나면 sf run",
        "done": "없음",
    }
    return steps.get(issue.state, run)
