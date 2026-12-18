"""승인 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-12: 문서 승인의 지적별 답, 반려 사유(BR-15), 대상이 바뀐 승인 찾기(BR-14, AC-09.3).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

Decision = Literal["approved", "rejected"]
FindingDecision = Literal["applied", "not_applied"]
# 화면의 세 가지 답. ERD approval_finding.decision 은 두 값이라 건너뜀은 사유에 표시한다.
ANSWERS = ("applied", "not_applied", "skipped")
SKIPPED_PREFIX = "건너뜀: "
_TARGET_SEP = "@"


class ReasonRequired(Exception):
    """사유가 있어야 하는 답(반려·반영 안 함·건너뜀)에 사유가 없다 (BR-15, AC-09.2·09.5)."""

    br_id = "BR-15"


@dataclass(frozen=True)
class FindingAnswer:
    """평가 지적 하나에 대한 승인자의 답 (ERD approval_finding)."""

    finding_text: str
    decision: FindingDecision
    reason: str | None
    review_id: str | None = None

    @classmethod
    def of(
        cls, finding_text: str, answer: str, reason: str, review_id: str | None = None
    ) -> FindingAnswer:
        """화면의 답(applied·not_applied·skipped)과 사유로 만든다. 사유가 없으면 ReasonRequired."""
        if answer not in ANSWERS:
            raise ValueError(f"알 수 없는 답: {answer} (가능: {', '.join(ANSWERS)})")
        if answer == "applied":
            return cls(finding_text, "applied", None, review_id)
        if not reason.strip():
            raise ReasonRequired(f"반영 안 함·건너뜀에는 사유가 있어야 합니다: {finding_text}")
        text = reason.strip() if answer == "not_applied" else SKIPPED_PREFIX + reason.strip()
        return cls(finding_text, "not_applied", text, review_id)


class TargetedApproval(Protocol):
    """무효 판정에 필요한 승인 기록의 값."""

    @property
    def id(self) -> str: ...

    @property
    def target_ref(self) -> str: ...

    @property
    def target_hash(self) -> str: ...

    @property
    def invalidated_at(self) -> str | None: ...


def document_target(filename: str, version: str) -> str:
    """문서 승인의 대상: <문서 이름>@<버전> (AC-09.1)."""
    return f"{filename}{_TARGET_SEP}{version}"


def ensure_decision(decision: Decision, comment: str | None) -> None:
    """반려에는 사유가 있어야 한다 (BR-15, AC-09.2)."""
    if decision == "rejected" and not (comment or "").strip():
        raise ReasonRequired("반려 사유가 없으면 반려할 수 없습니다 (BR-15)")


def stale_approvals(approvals: Iterable[TargetedApproval], current: Mapping[str, str]) -> list[str]:
    """아직 유효한 문서 승인 중 그 문서의 현재 해시와 다른 것의 id (BR-14, AC-09.3)."""
    stale = []
    for approval in approvals:
        filename = approval.target_ref.split(_TARGET_SEP, 1)[0]
        changed = filename in current and current[filename] != approval.target_hash
        if approval.invalidated_at is None and changed:
            stale.append(approval.id)
    return stale
