"""생산 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-13: 이슈 저장소(ERD issue·issue_dependency, spec_document·spec_check 조회)와
이슈 추적기(GitHub, gh CLI) 경계 (F-05, AC-05.1~05.5).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sf.production.domain import PlanTask


class TrackerUnavailable(Exception):
    """이슈 추적기(GitHub)에 연결할 수 없다 (AC-05.4)."""


@dataclass(frozen=True)
class IssueRecord:
    """issue 한 행."""

    id: str
    task_key: str
    github_number: int | None
    title: str
    area: str
    state: str


class IssueTracker(Protocol):
    """GitHub 이슈. 연결이 안 되면 TrackerUnavailable."""

    def create_issue(self, title: str, body: str, labels: list[str]) -> int: ...

    def issue_state(self, number: int) -> str: ...

    def close_issue(self, number: int) -> None: ...


class IssueRepository(Protocol):
    """공장 DB의 이슈 기록과, 이슈 생성 조건에 필요한 명세 상태 조회."""

    def package_id(self, name: str) -> str | None: ...

    def document_statuses(self, package_id: str) -> dict[str, str]: ...

    def latest_check_verdict(self, package_id: str) -> str | None: ...

    def issues(self, package_id: str) -> list[IssueRecord]: ...

    def add_issue(self, package_id: str, task: PlanTask, state: str) -> str: ...

    def add_dependency(self, issue_id: str, depends_on_id: str) -> None: ...

    def set_github_number(self, issue_id: str, number: int) -> None: ...

    def reopen_issue(self, issue_id: str, state: str) -> None:
        """GitHub 번호를 비우고 state 로 되돌린다 (T-33, AC-18.3)."""
        ...

    def set_synced_at(self, issue_id: str, synced_at: datetime) -> None: ...
