"""승인 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-12: 승인 기록 저장소 (ERD approval·approval_finding).
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from sf.approval.domain import CheckAnswer, FindingAnswer


@dataclass(frozen=True)
class ApprovalRecord:
    """approval 한 행 (무효 판정에 쓰는 열)."""

    id: str
    stage: str
    target_kind: str
    target_ref: str
    target_hash: str
    decision: str
    invalidated_at: str | None


@dataclass(frozen=True)
class NewApproval:
    """새 approval 한 행 (id 는 저장소가 붙인다)."""

    created_at: str
    stage: str
    target_kind: str
    target_ref: str
    target_hash: str
    approver: str
    decision: str
    comment: str | None


class ApprovalRepository(Protocol):
    """승인 기록. 승인·지적은 지우거나 고치지 않고 무효 시각만 남긴다 (BR-20)."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def add_approval(self, record: NewApproval) -> str: ...

    def add_finding(self, approval_id: str, answer: FindingAnswer, created_at: str) -> None: ...

    def approvals(self, target_kind: str) -> list[ApprovalRecord]: ...

    def invalidate(self, approval_id: str, invalidated_at: str) -> None: ...

    def add_check_item(
        self, approval_id: str, answer: CheckAnswer, issue_id: str | None, created_at: str
    ) -> None:
        """확인 항목 답 한 줄 (T-12, ERD approval_check_item). issue_id 는 실패 항목의 새 이슈."""
        ...
