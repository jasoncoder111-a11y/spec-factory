"""생산 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-13: 실행계획 작업(T-xx) 읽기, 이슈 제목·본문·라벨, 이슈 생성 조건(BR-05), 동기화 판정(AC-05.5).
T-33: 영향 범위 후보 작업은 다시 대기로 시작한다 (F-18, AC-18.3).
T-10: 시도 마감 규칙. 모델 서버 중단으로 끊긴 시도는 재시도 횟수에 넣지 않는다 (BR-10, AC-07.1).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Literal

ISSUE_STATES = ("waiting", "ready", "in_progress", "review", "done", "needs_human")

_TASK_RE = re.compile(r"^- \[([ xX])\] (T-\d+) (.+)$")
_META_RE = re.compile(r"^\s+관련:")
_CONDITION_RE = re.compile(r"^\s+- \[[ xX]\] (.+)$")
_FIELD_SEP = " · "
_NONE = "없음"

# 영향 범위로 다시 할 작업은 완료 여부와 상관없이 대기로 시작한다 (AC-18.3).
REWORK_STATE = "waiting"

SyncAction = Literal["close", "conflict", "none"]
AttemptOutcome = Literal["pass", "fail", "aborted"]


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


def _task(head: re.Match[str], meta: dict[str, str], conditions: list[str]) -> PlanTask:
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
    )


def parse_plan_tasks(text: str) -> list[PlanTask]:
    """실행계획 본문에서 작업을 문서 순서대로 읽는다. 코드 블록 안의 예시는 무시한다."""
    tasks: list[PlanTask] = []
    head: re.Match[str] | None = None
    meta: dict[str, str] = {}
    conditions: list[str] = []
    for line in _outside_code_blocks(text):
        match = _TASK_RE.match(line)
        if match:
            if head:
                tasks.append(_task(head, meta, conditions))
            head, meta, conditions = match, {}, []
        elif head and _META_RE.match(line):
            meta = _meta_fields(line)
        elif head and (condition := _CONDITION_RE.match(line)):
            conditions.append(condition.group(1).strip())
    if head:
        tasks.append(_task(head, meta, conditions))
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
    return sum(1 for close in closes if close.counted and close.outcome == "fail")
