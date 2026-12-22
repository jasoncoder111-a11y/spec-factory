"""생산 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-13: 실행계획 작업(T-xx) 읽기, 이슈 제목·본문·라벨, 이슈 생성 조건(BR-05), 동기화 판정(AC-05.5).
T-33: 영향 범위 후보 작업은 다시 대기로 시작한다 (F-18, AC-18.3).
T-10: 시도 마감 규칙. 모델 서버 중단으로 끊긴 시도는 재시도 횟수에 넣지 않는다 (BR-10, AC-07.1).
T-14: 이슈 실행 루프의 규칙. 브랜치 이름, 시작 조건(BR-08·BR-09, AC-06.1),
단계 순서, 재시도 상한(BR-10).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

ISSUE_STATES = ("waiting", "ready", "in_progress", "review", "done", "needs_human")

_TASK_RE = re.compile(r"^- \[([ xX])\] (T-\d+) (.+)$")
_WORK_RE = re.compile(r"^\s+작업:\s*(.+)$")
_META_RE = re.compile(r"^\s+관련:")
_CONDITION_RE = re.compile(r"^\s+- \[[ xX]\] (.+)$")
_FIELD_SEP = " · "
_NONE = "없음"

# 영향 범위로 다시 할 작업은 완료 여부와 상관없이 대기로 시작한다 (AC-18.3).
REWORK_STATE = "waiting"

SyncAction = Literal["close", "conflict", "none"]
AttemptOutcome = Literal["pass", "fail", "aborted"]
AttemptRole = Literal["test", "implement"]
RunVerdict = Literal["pass", "fail", "needs_human", "aborted", "idle"]

# 한 이슈의 단계 순서 (F-06, 7-cli-spec `sf run`). 앞 넷은 테스트 시도, 뒤 셋은 구현 시도에 남는다.
RUN_STAGES = ("branch", "extract", "plan", "test", "implement", "gate", "pr")
MAX_RETRY = 3
_STARTABLE = ("waiting", "ready")
_RERUNNABLE = ("waiting", "ready", "in_progress", "needs_human")


class PlanNotApproved(Exception):
    """실행계획(8-plan.md)이 승인되지 않았다 (7-cli-spec `sf plan` 종료 3)."""

    def __init__(self, status: str | None) -> None:
        self.status = status
        super().__init__(f"실행계획이 승인되지 않았습니다 (상태: {status or '없음'})")


class SpecCheckNotPassed(Exception):
    """최신 명세 점검이 통과가 아니다. 이슈를 만들 수 없다 (BR-05)."""

    br_id = "BR-05"

    def __init__(self, verdict: str | None) -> None:
        self.verdict = verdict
        super().__init__(f"명세 점검을 통과하지 않았습니다 (최신 판정: {verdict or '없음'})")


@dataclass(frozen=True)
class PlanTask:
    """실행계획 작업 하나 (8-plan §1 작업 형식)."""

    key: str
    title: str
    area: str
    complexity: str
    related: tuple[str, ...]
    depends: tuple[str, ...]
    conditions: tuple[str, ...]
    done: bool
    work: str = ""  # `작업:` 줄: 무엇을 어느 파일에 만드는가 (T-22)


def _outside_code_blocks(text: str) -> Iterator[str]:
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            yield line


def _split_list(value: str) -> tuple[str, ...]:
    value = value.strip()
    if not value or value == _NONE:
        return ()
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _meta_fields(line: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for part in line.strip().split(_FIELD_SEP):
        name, _, value = part.partition(":")
        fields[name.strip()] = value.strip()
    return fields


def _task(head: re.Match[str], meta: dict[str, str], conditions: list[str], work: str) -> PlanTask:
    area = meta.get("영역", "").split(" ")[0]
    return PlanTask(
        key=head.group(2),
        title=head.group(3).strip(),
        area=area,
        complexity=meta.get("복잡도", ""),
        related=_split_list(meta.get("관련", "")),
        depends=_split_list(meta.get("의존", "")),
        conditions=tuple(conditions),
        done=head.group(1) != " ",
        work=work,
    )


def parse_plan_tasks(text: str) -> list[PlanTask]:
    """실행계획 본문에서 작업을 문서 순서대로 읽는다. 코드 블록 안의 예시는 무시한다."""
    tasks: list[PlanTask] = []
    head: re.Match[str] | None = None
    meta: dict[str, str] = {}
    conditions: list[str] = []
    work = ""
    for line in _outside_code_blocks(text):
        match = _TASK_RE.match(line)
        if match:
            if head:
                tasks.append(_task(head, meta, conditions, work))
            head, meta, conditions, work = match, {}, [], ""
        elif head and _META_RE.match(line):
            meta = _meta_fields(line)
        elif head and (described := _WORK_RE.match(line)):
            work = described.group(1).strip()
        elif head and (condition := _CONDITION_RE.match(line)):
            conditions.append(condition.group(1).strip())
    if head:
        tasks.append(_task(head, meta, conditions, work))
    return tasks


def issue_title(task: PlanTask) -> str:
    """제목에 영역과 작업 번호를 넣는다 (F-05)."""
    return f"[{task.area.upper()}] {task.key} {task.title}"


def issue_labels(task: PlanTask) -> list[str]:
    """라벨은 영역과 복잡도 (F-05)."""
    return [label for label in (task.area, task.complexity) if label]


def issue_body(task: PlanTask) -> str:
    """이슈 본문: 관련 ID, 영역·복잡도, 선행 작업, 완료 조건 체크박스 (AC-05.2)."""
    lines = [
        f"관련: {', '.join(task.related) or _NONE}",
        f"영역: {task.area} · 복잡도: {task.complexity}",
        f"선행 작업: {', '.join(task.depends) or _NONE}",
        *([f"작업: {task.work}"] if task.work else []),
        "",
        "## 완료 조건",
        *(f"- [ ] {condition}" for condition in task.conditions),
    ]
    return "\n".join(lines) + "\n"


def initial_state(task: PlanTask) -> str:
    """실행계획에서 이미 체크된 작업은 완료, 나머지는 대기로 시작한다."""
    return "done" if task.done else "waiting"


def ensure_can_plan(plan_status: str | None, check_verdict: str | None) -> None:
    """실행계획 승인과 최신 명세 점검 통과가 있어야 이슈를 만든다 (BR-05)."""
    if plan_status != "approved":
        raise PlanNotApproved(plan_status)
    if check_verdict != "pass":
        raise SpecCheckNotPassed(check_verdict)


def sync_action(db_state: str, remote_state: str) -> SyncAction:
    """공장 DB 기준 동기화 판정 (AC-05.5). GitHub 만 닫혔으면 충돌로 남긴다."""
    if db_state == "done":
        return "close" if remote_state == "open" else "none"
    return "conflict" if remote_state == "closed" else "none"


@dataclass(frozen=True)
class AttemptClose:
    """시도 하나의 마감: ERD attempt.outcome·counted."""

    outcome: AttemptOutcome
    counted: bool


def close_interrupted() -> AttemptClose:
    """모델 서버 중단·장비 종료로 끊긴 시도. 재시도 횟수에 넣지 않는다 (BR-10, AC-07.1)."""
    return AttemptClose(outcome="aborted", counted=False)


def close_judged(passed: bool) -> AttemptClose:
    """관문이 판정한 시도. 통과·실패 모두 센다 (BR-10)."""
    return AttemptClose(outcome="pass" if passed else "fail", counted=True)


def counted_failures(closes: Iterable[AttemptClose]) -> int:
    """재시도 상한과 비교할 실패 수. 세지 않는 시도는 뺀다 (BR-10)."""
    return sum(1 for close in closes if counts_as_failure(close))


def stage_failure_counts(
    rows: Iterable[tuple[str, str, AttemptClose | None]],
) -> dict[str, int]:
    """(role, author, close) 시도들에서 단계별로 세는 에이전트 실패 수 (BR-10 단계별, T-22).

    재시도 상한은 테스트 작성·구현 단계마다 따로 센다. 사람 시도·끊긴 시도는 넣지 않는다.
    """
    counts: dict[str, int] = {}
    for role, author, close in rows:
        if author == "agent" and close is not None and counts_as_failure(close):
            counts[role] = counts.get(role, 0) + 1
    return counts


class BackendNotApproved(Exception):
    """backend 승인이 유효하지 않아 화면(fe) 이슈를 시작할 수 없다 (BR-09, AC-06.1)."""

    br_id = "BR-09"


class IssueNotRunnable(Exception):
    """번호에 맞는 이슈가 없거나, 이미 검토 대기·완료라 실행할 수 없다 (7-cli-spec 종료 3)."""

    def __init__(self, number: int | str, state: str | None) -> None:
        self.number = number
        self.state = state
        reason = "없는 이슈" if state is None else f"상태 {state}"
        super().__init__(f"#{number} 은 실행할 수 없습니다 ({reason})")


class UncommittedFiles(Exception):
    """다른 브랜치에 커밋하지 않은 파일이 있어 이슈 브랜치로 옮겨 갈 수 없다 (T-22, 종료 3)."""

    def __init__(self, paths: Sequence[str]) -> None:
        self.paths = tuple(paths)
        super().__init__(f"커밋하지 않은 파일이 {len(self.paths)}개 있습니다")


class RunnableIssue(Protocol):
    """실행 대상 판정에 필요한 이슈의 값."""

    @property
    def id(self) -> str: ...

    @property
    def area(self) -> str: ...

    @property
    def state(self) -> str: ...


def branch_name(number: int) -> str:
    """이슈마다 feature-<번호> 브랜치 (F-06, AGENTS.md)."""
    return f"feature-{number}"


def ensure_can_start(area: str, backend_approved: bool) -> None:
    """fe 이슈는 backend 승인이 유효할 때만 시작한다 (BR-09, AC-06.1)."""
    if area == "fe" and not backend_approved:
        raise BackendNotApproved("backend 승인이 유효하기 전에는 화면(fe) 이슈를 시작하지 않습니다")


def ensure_rerunnable(number: int | str, state: str | None) -> None:
    """번호로 고른 이슈는 대기·준비·진행 중·사람 필요일 때만 돌린다. 검토 대기·완료는 끝난 일."""
    if state not in _RERUNNABLE:
        raise IssueNotRunnable(number, state)


def ready_issue_ids(
    issues: Sequence[RunnableIssue], deps: Mapping[str, set[str]], backend_approved: bool
) -> list[str]:
    """대기·준비 중 선행 이슈가 모두 완료인 것. fe 는 backend 승인도 있어야 한다 (BR-08, BR-09)."""
    done = {issue.id for issue in issues if issue.state == "done"}
    return [
        issue.id
        for issue in issues
        if issue.state in _STARTABLE
        and deps.get(issue.id, set()) <= done
        and (issue.area != "fe" or backend_approved)
    ]


def resumable_issue_ids(issues: Sequence[RunnableIssue], backend_approved: bool) -> list[str]:
    """끊긴(진행 중) 이슈. fe 는 backend 승인이 무효가 되었으면 잇지 않는다 (BR-09, BR-14)."""
    return [
        issue.id
        for issue in issues
        if issue.state == "in_progress" and (issue.area != "fe" or backend_approved)
    ]


def blocked_fe_count(
    issues: Sequence[RunnableIssue], deps: Mapping[str, set[str]], backend_approved: bool
) -> int:
    """backend 승인만 없어 기다리는 fe 이슈 수 (WF-F04 "FE n건은 backend 승인 전")."""
    if backend_approved:
        return 0
    area = {issue.id: issue.area for issue in issues}
    startable = resumable_issue_ids(issues, True) + ready_issue_ids(issues, deps, True)
    return sum(1 for i in startable if area[i] == "fe")


def retry_exhausted(failures: int, max_retry: int) -> bool:
    """세는 실패가 상한에 이르렀다 (BR-10)."""
    return failures >= max_retry


def counts_as_failure(close: AttemptClose) -> bool:
    """재시도 횟수를 하나 늘리는 마감인가 (BR-10, AC-07.1)."""
    return close.counted and close.outcome == "fail"
