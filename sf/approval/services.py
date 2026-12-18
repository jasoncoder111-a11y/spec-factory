"""승인 컨텍스트 유스케이스 (아키텍처 §3.2).

T-12: 문서 승인 sf approve <문서> (F-09, AC-09.1·09.2·09.3·09.5, BR-14, BR-15).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sf.approval.domain import (
    Decision,
    FindingAnswer,
    ensure_decision,
    stale_approvals,
)
from sf.approval.ports import ApprovalRepository, NewApproval


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class DocumentApproval:
    """문서 승인 요청: 단계(문서 종류), 대상(문서@버전)과 해시, 승인자, 결정, 의견, 지적별 답."""

    stage: str
    target_ref: str
    target_hash: str
    approver: str
    decision: Decision
    comment: str | None
    answers: Sequence[FindingAnswer]


def approve_document(
    repo: ApprovalRepository,
    request: DocumentApproval,
    clock: Callable[[], datetime] = _utc_now,
) -> str:
    """승인·반려와 지적별 답을 한 트랜잭션으로 남기고 approval id 를 돌려준다.

    사유 없는 반려는 아무것도 쓰기 전에 ReasonRequired (BR-15, AC-09.2).
    """
    ensure_decision(request.decision, request.comment)
    now = clock().isoformat()
    with repo.transaction():
        approval_id = repo.add_approval(
            NewApproval(
                now,
                request.stage,
                "document",
                request.target_ref,
                request.target_hash,
                request.approver,
                request.decision,
                (request.comment or "").strip() or None,
            )
        )
        for answer in request.answers:
            repo.add_finding(approval_id, answer, now)
    return approval_id


def invalidate_changed(
    repo: ApprovalRepository,
    current: Mapping[str, str],
    clock: Callable[[], datetime] = _utc_now,
) -> list[str]:
    """문서가 바뀐(현재 해시가 다른) 유효한 문서 승인을 무효로 하고 그 단계를 돌려준다 (BR-14)."""
    records = {r.id: r for r in repo.approvals("document")}
    stale = stale_approvals(records.values(), current)
    now = clock().isoformat()
    with repo.transaction():
        for approval_id in stale:
            repo.invalidate(approval_id, now)
    return [records[approval_id].stage for approval_id in stale]
