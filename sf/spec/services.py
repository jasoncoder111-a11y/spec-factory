"""명세 컨텍스트 유스케이스 (아키텍처 §3.2).

T-08: 명세 패키지 반입 (F-04, BR-22, ERD spec_package·spec_document·spec_item·trace_link).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sf.spec.domain import ParsedDocument, SpecVersionConflict, document_kind, parse_document
from sf.spec.ports import DocumentRecord, ItemRecord, LinkRecord, SpecRepository

# 같은 입력이면 같은 id가 나오도록 결정적 UUID(uuid5)를 쓴다 (BR-22).
_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "specfactory/spec")

Parsed = Sequence[tuple[str, ParsedDocument]]


@dataclass(frozen=True)
class IngestResult:
    """반입 결과: 읽은 문서 수, 쓴 항목·링크 수, 건너뛴(내용 같은) 문서 수."""

    documents: int
    items: int
    links: int
    skipped: int


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _id(*parts: str) -> str:
    return str(uuid.uuid5(_ID_NAMESPACE, "|".join(parts)))


def ingest_package(
    repo: SpecRepository,
    name: str,
    root_path: str,
    files: Mapping[str, str],
    clock: Callable[[], datetime] = _utc_now,
) -> IngestResult:
    """문서 8종을 읽어 spec_item·trace_link 에 넣는다. 한 번의 반입은 트랜잭션 하나.

    같은 (종류, 버전)이 같은 해시면 건너뛰고, 다른 해시면 아무것도 쓰기 전에
    SpecVersionConflict 를 낸다 (BR-22).
    """
    parsed = [(f, parse_document(f, files[f])) for f in sorted(files) if document_kind(f)]
    with repo.transaction():
        existing_id = repo.find_package_id(name)
        package_id = existing_id or _id("package", name)
        new_docs = _new_documents(repo, package_id, parsed) if existing_id else parsed
        if not new_docs:
            return IngestResult(len(parsed), 0, 0, len(parsed))
        now = clock().isoformat()
        if existing_id is None:
            repo.add_package(package_id, now, name, root_path)
        items = _store_documents(repo, package_id, new_docs, now)
        links = _store_links(repo, package_id, parsed, now)
    return IngestResult(len(parsed), items, links, len(parsed) - len(new_docs))


def _new_documents(repo: SpecRepository, package_id: str, parsed: Parsed) -> Parsed:
    """이미 있는 (종류, 버전)은 해시가 같으면 빼고, 다르면 충돌."""
    new_docs = []
    for filename, doc in parsed:
        stored = repo.find_document_hash(package_id, doc.kind, doc.version)
        if stored is None:
            new_docs.append((filename, doc))
        elif stored != doc.content_hash:
            raise SpecVersionConflict(doc.kind, doc.version)
    return new_docs


def _store_documents(repo: SpecRepository, package_id: str, new_docs: Parsed, now: str) -> int:
    """새 문서 행(앞 버전 연결)을 넣고 그 문서의 항목을 넣거나 고친다."""
    count = 0
    for filename, doc in new_docs:
        doc_id = _id("document", package_id, doc.kind, doc.version)
        prev_id = repo.latest_document_id(package_id, doc.kind)
        repo.add_document(
            DocumentRecord(
                doc_id, now, package_id, doc.kind, doc.version, filename, doc.content_hash, prev_id
            )
        )
        for item in doc.items:
            repo.upsert_item(
                ItemRecord(
                    _id("item", package_id, item.key),
                    now,
                    package_id,
                    doc_id,
                    item.key,
                    item.kind,
                    item.title,
                    item.content_hash,
                    item.line,
                )
            )
            count += 1
    return count


def _store_links(repo: SpecRepository, package_id: str, parsed: Parsed, now: str) -> int:
    """문서마다 정의 항목에서 나가는 링크를 맞춘다. 정의 없는 참조는 링크를 만들지 않는다."""
    ids = repo.item_ids_by_key(package_id)
    count = 0
    for _, doc in parsed:
        from_ids = [ids[i.key] for i in doc.items if i.key in ids]
        links = [
            LinkRecord(
                _id("link", ids[r.from_key], ids[r.to_key], r.link_kind, r.source),
                now,
                ids[r.from_key],
                ids[r.to_key],
                r.link_kind,
                r.source,
            )
            for r in doc.refs
            if r.from_key in ids and r.to_key in ids
        ]
        count += repo.replace_links(from_ids, links)
    return count
