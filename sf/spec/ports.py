"""명세 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-08: 명세 반입이 쓰는 저장소 경계 (ERD spec_package·spec_document·spec_item·trace_link).
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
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


class SpecRepository(Protocol):
    """명세 저장소. 어댑터가 트랜잭션 경계를 제공한다."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def find_package_id(self, name: str) -> str | None: ...

    def add_package(self, package_id: str, created_at: str, name: str, root_path: str) -> None: ...

    def find_document_hash(self, package_id: str, kind: str, version: str) -> str | None: ...

    def latest_document_id(self, package_id: str, kind: str) -> str | None: ...

    def add_document(self, record: DocumentRecord) -> None: ...

    def upsert_item(self, record: ItemRecord) -> None: ...

    def item_ids_by_key(self, package_id: str) -> dict[str, str]: ...

    def replace_links(self, from_item_ids: Sequence[str], links: Sequence[LinkRecord]) -> int:
        """주어진 항목에서 나가는 문서·x_req 링크를 links 로 맞추고 새로 넣은 수를 돌려준다."""
        ...
