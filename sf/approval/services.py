"""승인 컨텍스트 유스케이스 (아키텍처 §3.2).

T-12: 문서 승인 sf approve <문서> (F-09, AC-09.1·09.2·09.3·09.5, BR-14, BR-15).
T-12·T-19: backend 승인 sf approve backend (AC-09.6·09.7, BR-16).
T-24: final 승인 sf approve final (AC-09.1·09.2·09.6, BR-16).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sf.approval.domain import (
    STAGE_BACKEND,
    STAGE_FINAL,
    CheckAnswer,
    Decision,
    FindingAnswer,
    backend_changes,
    ensure_decision,
    stale_approvals,
)
from sf.approval.ports import (
    ApprovalRepository,
    ChangeHistory,
    HistoryUnavailable,
    NewApproval,
)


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


# ---------------------------------------------------------------- backend 승인 (T-12·T-19)


@dataclass(frozen=True)
class BackendApproval:
    """backend 승인 요청: 대상 커밋과 backend 트리 해시, 승인자, 결정, 의견, 항목별 답."""

    commit: str
    tree_hash: str
    approver: str
    decision: Decision
    comment: str | None
    answers: Sequence[CheckAnswer]


@dataclass(frozen=True)
class BackendApprovalResult:
    approval_id: str
    issues: dict[int, str]  # 실패 항목 번호 → 새 이슈 표시(번호 또는 작업 키)
    invalidated: int


def approve_backend(
    repo: ApprovalRepository,
    request: BackendApproval,
    open_issue: Callable[[CheckAnswer, str], tuple[str, str]],
    clock: Callable[[], datetime] = _utc_now,
) -> BackendApprovalResult:
    """backend 승인·반려와 확인 항목을 남긴다 (F-09, AC-09.1·09.6·09.7, BR-14·BR-16).

    backend 가 바뀐(트리 해시가 다른) 이전 backend 승인은 무효로 한다. 실패 항목마다
    open_issue(답, 시각) 로 새 이슈를 만들어 (issue id, 표시) 를 받고 항목에 잇는다.
    """
    ensure_decision(request.decision, request.comment)
    now = clock().isoformat()
    stale = [
        r.id
        for r in repo.approvals("commit")
        if r.stage == STAGE_BACKEND
        and r.invalidated_at is None
        and r.target_hash != request.tree_hash
    ]
    record = NewApproval(now, STAGE_BACKEND, "commit", request.commit, request.tree_hash,
                         request.approver, request.decision,
                         (request.comment or "").strip() or None)  # fmt: skip
    with repo.transaction():
        for approval_id in stale:
            repo.invalidate(approval_id, now)
        approval_id, issues = _add_checked(repo, record, request.answers, open_issue)
    return BackendApprovalResult(approval_id, issues, len(stale))


def _add_checked(
    repo: ApprovalRepository,
    record: NewApproval,
    answers: Sequence[CheckAnswer],
    open_issue: Callable[[CheckAnswer, str], tuple[str, str]],
) -> tuple[str, dict[int, str]]:
    """승인 한 행과 확인 항목들을 남긴다. 실패 항목은 새 이슈에 잇는다 (AC-09.6)."""
    approval_id = repo.add_approval(record)
    issues: dict[int, str] = {}
    for answer in answers:
        issue_id = None
        if answer.result == "fail":
            issue_id, label = open_issue(answer, record.created_at)
            issues[answer.item_no] = label
        repo.add_check_item(approval_id, answer, issue_id, record.created_at)
    return approval_id, issues


@dataclass(frozen=True)
class BackendInvalidation:
    """무효가 된 backend 승인: 승인한 커밋, 까닭이 된 파일. 비교할 수 없었으면 reason."""

    commit: str
    files: tuple[str, ...]
    reason: str | None


def invalidate_backend(
    repo: ApprovalRepository,
    history: ChangeHistory,
    clock: Callable[[], datetime] = _utc_now,
) -> BackendInvalidation | None:
    """승인한 커밋 뒤로 main 의 backend 가 바뀌었으면 승인을 무효로 한다 (T-22, BR-14, AC-09.3).

    유효한 최신 결정이 승인일 때만 본다. 앞선 유효 승인이 되살아나지 않게 함께 무효로 한다.
    바뀐 파일을 알 수 없으면 무효 쪽으로 본다. 유지하면 None.
    """
    valid = [
        r for r in repo.approvals("commit")
        if r.stage == STAGE_BACKEND and r.invalidated_at is None
    ]  # fmt: skip
    if not valid or valid[-1].decision != "approved":
        return None
    commit = valid[-1].target_ref
    files: tuple[str, ...] = ()
    reason = None
    try:
        files = backend_changes(history.changed_since(commit))
    except HistoryUnavailable as exc:
        reason = str(exc)
    if not files and reason is None:
        return None
    now = clock().isoformat()
    with repo.transaction():
        for record in valid:
            if record.decision == "approved":
                repo.invalidate(record.id, now)
    return BackendInvalidation(commit, files, reason)


# ---------------------------------------------------------------- final 승인 (T-24)


@dataclass(frozen=True)
class FinalApproval:
    """final 승인 요청: 대상 커밋(HEAD), 승인자, 결정, 의견, 항목별 답."""

    commit: str
    approver: str
    decision: Decision
    comment: str | None
    answers: Sequence[CheckAnswer]


@dataclass(frozen=True)
class FinalApprovalResult:
    approval_id: str
    issues: dict[int, str]  # 실패 항목 번호 → 새 이슈 표시(번호 또는 작업 키)


def approve_final(
    repo: ApprovalRepository,
    request: FinalApproval,
    open_issue: Callable[[CheckAnswer, str], tuple[str, str]],
    clock: Callable[[], datetime] = _utc_now,
) -> FinalApprovalResult:
    """final 승인·반려와 확인 항목을 남긴다 (F-09, AC-09.1·09.2·09.6, BR-16).

    대상은 커밋 해시(target_ref = target_hash). 선행 조건(backend 승인·E2E 통과)은 부르는 쪽이
    final_shortfalls 로 먼저 확인한다. backend 승인은 건드리지 않는다.
    """
    ensure_decision(request.decision, request.comment)
    record = NewApproval(clock().isoformat(), STAGE_FINAL, "commit", request.commit,
                         request.commit, request.approver, request.decision,
                         (request.comment or "").strip() or None)  # fmt: skip
    with repo.transaction():
        approval_id, issues = _add_checked(repo, record, request.answers, open_issue)
    return FinalApprovalResult(approval_id, issues)
