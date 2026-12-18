"""생산 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-13: 이슈 저장소(ERD issue·issue_dependency, spec_document·spec_check 조회)와
이슈 추적기(GitHub, gh CLI) 경계 (F-05, AC-05.1~05.5).
T-10: 로컬 모델 서버 경계 (아키텍처 §2.1 L·I, §8, NFR-03).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sf.production.domain import PlanTask


class TrackerUnavailable(Exception):
    """이슈 추적기(GitHub)에 연결할 수 없다 (AC-05.4)."""


class ModelServerDown(Exception):
    """모델 서버가 죽었거나 응답하지 않는다(연결 거부·시간 초과·5xx).

    재시도 횟수에 넣지 않는다 (BR-10, AC-07.1).
    """


class ModelRequestRejected(Exception):
    """모델 서버가 요청을 거부했다(4xx: 잘못된 요청·없는 모델). 서버 중단이 아니다."""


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


@dataclass(frozen=True)
class ChatMessage:
    """대화 메시지 하나 (OpenAI 호환 role·content)."""

    role: str
    content: str


@dataclass(frozen=True)
class ChatReply:
    """모델의 답. reasoning 은 생각 과정(없으면 빈 문자열)."""

    content: str
    reasoning: str
    model: str


class ModelServer(Protocol):
    """로컬 모델 서버. 서버가 죽으면 ModelServerDown, 요청이 거부되면 ModelRequestRejected."""

    def chat(self, messages: Sequence[ChatMessage], max_tokens: int) -> ChatReply: ...
