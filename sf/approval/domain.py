"""승인 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-12: 문서 승인의 지적별 답, 반려 사유(BR-15), 대상이 바뀐 승인 찾기(BR-14, AC-09.3).
T-12·T-19: backend 수동 확인 목록과 항목별 답 (AC-09.6·09.7, BR-16).
T-24: final 수동 확인 목록과 선행 조건(backend 승인·HEAD 의 E2E 통과·커밋 안 된 변경 없음).
"""

from __future__ import annotations

import re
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


# ---------------------------------------------------------------- backend 승인 (T-12·T-19)

CheckResult = Literal["pass", "fail", "skipped"]
CHECK_RESULTS: tuple[CheckResult, ...] = ("pass", "fail", "skipped")
STAGE_BACKEND = "backend"
# backend 수동 확인 목록의 고정 항목 (SC-04.3, NFR-07, NFR-14, BR-24). 검토 의견이 뒤에 붙는다.
BACKEND_CHECKLIST = (
    "Swagger UI 에서 핵심 API 를 직접 호출해 응답과 오류 형식(code·message·br_id)을 확인했다",
    "현업 엑셀 샘플을 가져와 미리보기·오류 행 안내·반영 결과를 확인했다",
    "내보낸 엑셀을 고쳐 다시 가져왔을 때 충돌·거부 행이 BR ID 와 함께 나온다",
    "7-swagger.json 의 API 가 PRD 기능(FR)을 모두 덮는다",
    "ERD 의 엔티티·제약조건이 업무 규칙(BR)과 맞다",
    "업무 규칙(BR)이 services 에 있고 뷰·API·모델에는 없다 (NFR-14)",
    "서비스가 파일·시간·외부 요소를 주입받아 테스트에서 바꿀 수 있다 (NFR-14)",
    "서버가 127.0.0.1 에서만 열리고 비밀키가 코드에 없다 (NFR-07, BR-24)",
    "마감 관문의 [주의] 항목(예: 엑셀 왕복 시험 없음)을 확인했다",
    "사람이 손댄 커밋(author = human)의 내용을 확인했다",
)


@dataclass(frozen=True)
class CheckAnswer:
    """확인 항목 하나의 답 (ERD approval_check_item). 실패 항목은 새 이슈가 된다 (AC-09.6)."""

    item_no: int
    item_text: str
    result: CheckResult
    comment: str | None

    @classmethod
    def of(cls, item_no: int, item_text: str, result: str, comment: str) -> CheckAnswer:
        """건너뜀은 의견이 필수 (BR-16, AC-09.6). 없으면 ReasonRequired."""
        if result not in CHECK_RESULTS:
            raise ValueError(f"알 수 없는 답: {result} (가능: {', '.join(CHECK_RESULTS)})")
        if result == "skipped" and not comment.strip():
            raise ReasonRequired(f"건너뜀에는 의견이 있어야 합니다 (BR-16): {item_text}")
        return cls(item_no, item_text, result, comment.strip() or None)


# 승인 뒤에 바뀌어도 되는 backend 파일: 화면(fe) 이슈가 고치는 것뿐이다 (T-22, BR-14).
# 이슈 관문이 전체 테스트와 스웨거 비교를 통과시켜야 병합된다. 여기 없는 새 파일은 무효 쪽이다.
_SCREEN_EDITABLE = re.compile(
    r"backend/(?:apps/[^/]+/(?:(?:views|urls|selectors)\.py|tests/.+)|config/urls\.py)"
)
_SWAGGER = "docs/7-swagger.json"


def backend_changes(paths: Iterable[str]) -> tuple[str, ...]:
    """바뀐 파일 중 backend 승인을 무효로 하는 것 (BR-14, AC-09.3). backend/ 밖은 스웨거만 본다."""
    return tuple(
        sorted(
            path
            for path in set(paths)
            if path == _SWAGGER
            or (path.split("/", 1)[0] == "backend" and not _SCREEN_EDITABLE.fullmatch(path))
        )
    )


def backend_checklist(review_notes: Iterable[str]) -> tuple[str, ...]:
    """고정 항목 뒤에 검토 모델 의견을 항목으로 붙인다 (AC-09.7). 같은 문장은 한 번만."""
    items = list(BACKEND_CHECKLIST)
    for note in review_notes:
        if note.strip() and note not in items:
            items.append(note.strip())
    return tuple(items)


# ---------------------------------------------------------------- final 승인 (T-24)

STAGE_FINAL = "final"
# final 수동 확인 목록 (와이어프레임 §6.1, SC-04.7, AC-09.1). 대상은 HEAD 커밋이다.
FINAL_CHECKLIST = (
    "사용자 시나리오(SC)를 화면에서 직접 끝까지 해 보았다 (SC-04.7)",
    "E2E 관문의 스크린샷을 훑어 화면 깨짐·잘린 글자가 없다",
    "빈 목록·오류·확인 창의 안내 문구가 와이어프레임과 맞다",
    "엑셀 내보내기·가져오기를 화면에서 한 번 해 보았다",
    "화면 이슈에서 사람이 손댄 커밋(author = human)의 내용을 확인했다",
    "앱 정보 화면의 버전·오픈소스 고지가 보인다",
)
BackendState = Literal["valid", "invalid", "none"]
E2EState = Literal["pass", "fail", "none"]
REAPPROVE_BACKEND = "sf gate backend 후 sf approve backend"


class StagedApproval(Protocol):
    """선행 승인 판정에 필요한 승인 기록의 값."""

    @property
    def stage(self) -> str: ...

    @property
    def decision(self) -> str: ...

    @property
    def invalidated_at(self) -> str | None: ...


@dataclass(frozen=True)
class Shortfall:
    """final 승인 선행 조건 중 모자란 것 하나와 다음 할 일 (BR-16, AC-09.4)."""

    code: str
    message: str
    next_step: str


def valid_backend_approval[A: StagedApproval](records: Iterable[A]) -> A | None:
    """무효가 아닌 마지막 backend 결정이 승인이면 그 기록, 아니면 None (BR-14)."""
    valid = [r for r in records if r.stage == STAGE_BACKEND and r.invalidated_at is None]
    return valid[-1] if valid and valid[-1].decision == "approved" else None


def backend_approval_state(records: Iterable[StagedApproval]) -> BackendState:
    """backend 승인 상태: 유효(valid), 승인했으나 지금은 무효(invalid), 승인한 적 없음(none)."""
    backend = [r for r in records if r.stage == STAGE_BACKEND]
    if valid_backend_approval(backend) is not None:
        return "valid"
    return "invalid" if any(r.decision == "approved" for r in backend) else "none"


_BACKEND_SHORTFALL = {
    "none": Shortfall("backend_missing", "backend 승인이 없습니다", REAPPROVE_BACKEND),
    "invalid": Shortfall(
        "backend_invalid",
        "backend 승인이 무효가 되었거나 마지막 backend 결정이 반려입니다",
        REAPPROVE_BACKEND,
    ),
}
_E2E_SHORTFALL = {
    "none": Shortfall("e2e_missing", "이 커밋의 E2E 관문 통과 기록이 없습니다", "sf gate e2e"),
    "fail": Shortfall(
        "e2e_failed", "이 커밋의 마지막 E2E 관문이 실패했습니다", "고쳐 커밋한 뒤 sf gate e2e"
    ),
}
_UNCOMMITTED = Shortfall(
    "uncommitted", "커밋하지 않은 변경이 있습니다", "변경을 되돌리거나 커밋한 뒤 sf gate e2e"
)


def final_shortfalls(backend: str, e2e: str, uncommitted: bool) -> tuple[Shortfall, ...]:
    """final 승인 선행 조건 중 모자란 것 전부. backend·E2E·커밋 순서 (BR-16, AC-09.4)."""
    found = [_BACKEND_SHORTFALL.get(backend), _E2E_SHORTFALL.get(e2e)]
    found.append(_UNCOMMITTED if uncommitted else None)
    return tuple(s for s in found if s is not None)
