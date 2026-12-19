"""명세 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-08: 명세 반입이 쓰는 저장소 경계 (ERD spec_package·spec_document·spec_item·trace_link).
T-07: 프로젝트 생성이 쓰는 파일·git·GitHub 경계 (F-01, AC-01.3, AC-01.4).
T-33: 영향 범위 조회가 쓰는 항목·추적 링크 읽기 (F-18, AC-18.1).
T-09: 명세 점검이 쓰는 문서 상태 읽기와 점검 기록 (F-04, ERD spec_check).
T-11: 문서 평가가 쓰는 평가 모델 경계와 평가 기록 (F-03, ERD review).
T-12: 문서 승인이 읽는 최신 평가와 승인 표시 (F-09, AC-09.5).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class DocumentRecord:
    """spec_document 한 행."""

    id: str
    created_at: str
    package_id: str
    kind: str
    version: str
    path: str
    content_hash: str
    prev_document_id: str | None


@dataclass(frozen=True)
class ItemRecord:
    """spec_item 한 행. (package_id, item_key) 기준으로 넣거나 고친다."""

    id: str
    created_at: str
    package_id: str
    document_id: str
    item_key: str
    kind: str
    title: str
    content_hash: str
    line: int | None


@dataclass(frozen=True)
class LinkRecord:
    """trace_link 한 행 (to_item_id 대상만)."""

    id: str
    created_at: str
    from_item_id: str
    to_item_id: str
    link_kind: str
    source: str


@dataclass(frozen=True)
class CheckRecord:
    """spec_check 한 행 (id 는 저장소가 붙인다)."""

    created_at: str
    package_id: str
    package_hash: str
    verdict: str
    violation_count: int
    report_path: str


@dataclass(frozen=True)
class ItemSummary:
    """spec_item 의 ID·종류·제목."""

    key: str
    kind: str
    title: str


@dataclass(frozen=True)
class TraceRef:
    """trace_link 한 행을 ID 로 푼 것. to_key 와 to_ref 중 하나만 있다."""

    from_key: str
    to_key: str | None
    to_ref: str | None
    link_kind: str


@dataclass(frozen=True)
class ReviewRecord:
    """review 한 행 (id 는 저장소가 붙인다). 기준마다 한 행."""

    created_at: str
    document_id: str
    reviewer_model: str
    criterion: str
    score: int
    finding_count: int
    report_path: str


@dataclass(frozen=True)
class ReviewRow:
    """review 한 행 (승인이 읽는 열, T-12)."""

    id: str
    created_at: str
    reviewer_model: str
    criterion: str
    report_path: str


class ReviewModelUnavailable(Exception):
    """평가 모델 서버에 연결할 수 없다 (7-cli-spec `sf review` 종료 3)."""


class ReviewModel(Protocol):
    """문서 평가 모델. name 은 기록에 남는 모델 이름. 서버가 없으면 ReviewModelUnavailable."""

    @property
    def name(self) -> str: ...

    def ask(self, prompt: str, max_tokens: int) -> str: ...


class SpecRepository(Protocol):
    """명세 저장소. 어댑터가 트랜잭션 경계를 제공한다."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def find_package_id(self, name: str) -> str | None: ...

    def add_package(self, package_id: str, created_at: str, name: str, root_path: str) -> None: ...

    def find_document_hash(self, package_id: str, kind: str, version: str) -> str | None: ...

    def latest_document_id(self, package_id: str, kind: str) -> str | None: ...

    def document_status(self, package_id: str, kind: str, version: str) -> str | None: ...

    def add_check(self, record: CheckRecord) -> None: ...

    def add_document(self, record: DocumentRecord) -> None: ...

    def upsert_item(self, record: ItemRecord) -> None: ...

    def item_ids_by_key(self, package_id: str) -> dict[str, str]: ...

    def replace_links(self, from_item_ids: Sequence[str], links: Sequence[LinkRecord]) -> int:
        """주어진 항목에서 나가는 문서·x_req 링크를 links 로 맞추고 새로 넣은 수를 돌려준다."""
        ...

    def item_summaries(self, package_id: str) -> list[ItemSummary]: ...

    def trace_refs(self, package_id: str) -> list[TraceRef]:
        """패키지 항목에서 나가는 모든 추적 링크 (항목 간·코드·테스트)."""
        ...

    def document_id(self, package_id: str, kind: str, version: str) -> str | None: ...

    def add_review(self, record: ReviewRecord) -> None: ...

    def reviews_of(self, document_id: str) -> list[ReviewRow]: ...

    def mark_approved(self, document_id: str) -> None: ...

    def mark_reviewed(self, document_id: str) -> None:
        """초안(draft) 문서만 평가완료(reviewed)로 바꾼다. 다른 상태는 그대로 둔다."""
        ...


class GitHubUnavailable(Exception):
    """GitHub에 연결할 수 없다(gh 없음·인증 없음·네트워크 오류). 로컬만 남기고 경고 (AC-01.4)."""


class ProjectFiles(Protocol):
    """프로젝트 템플릿 파일 (아키텍처 §7.2)."""

    def is_empty(self, target: Path) -> bool:
        """폴더가 없거나 비어 있으면 True."""
        ...

    def create(self, target: Path, project: str) -> Mapping[str, str]:
        """템플릿을 target 에 펼치고 텍스트 파일의 {상대 경로(posix): 내용}을 돌려준다."""
        ...


class VersionControl(Protocol):
    """로컬 git 저장소."""

    def init(self, target: Path) -> None: ...

    def commit_all(self, target: Path, message: str) -> None: ...


class GitHubRepos(Protocol):
    """GitHub 저장소 만들기. 프로젝트 생성이 쓰는 메서드만 둔다 (아키텍처 §2.1 I)."""

    def create_private(self, name: str, target: Path) -> str:
        """비공개 저장소를 만들어 target 과 연결하고 주소를 돌려준다. 실패는 GitHubUnavailable."""
        ...
