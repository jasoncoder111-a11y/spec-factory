"""명세 컨텍스트 유스케이스 (아키텍처 §3.2).

T-08: 명세 패키지 반입 (F-04, BR-22, ERD spec_package·spec_document·spec_item·trace_link).
T-07: 프로젝트 생성 sf new (F-01, AC-01.1~01.4, WF-F01).
T-33: 영향 범위 조회 sf impact (F-18, AC-18.1·18.2, WF-F10).
T-09: 명세 점검 sf check (F-04, AC-04.1~04.3, BR-05, ERD spec_check).
T-11: 문서 평가 sf review (F-03, AC-03.1~03.3, BR-06, ERD review).
T-12: 문서 승인이 쓰는 최신 평가 조회와 승인 표시 (F-09, AC-09.5).
T-31: 문서 초안 보조 sf draft (F-02, AC-02.1~02.3, BR-03).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from sf.spec.domain import (
    DEFAULT_VERSION,
    DOCUMENT_FILES,
    DOCUMENT_KINDS,
    CheckReport,
    DocumentsNotApproved,
    GitHubLink,
    ParsedDocument,
    ProjectFolderNotEmpty,
    ProjectNameTaken,
    SpecVersionConflict,
    UnknownSpecItem,
    check_package,
    document_kind,
    downstream,
    package_hash,
    parse_document,
    review_blockers,
)
from sf.spec.draft import (
    DraftQuestion,
    draft_prompt,
    next_version,
    parse_draft,
    question_topics,
    questions_report,
    template_sections,
)
from sf.spec.ports import (
    CheckRecord,
    DocumentRecord,
    GitHubRepos,
    GitHubUnavailable,
    ItemRecord,
    LinkRecord,
    ProjectFiles,
    ReviewModel,
    ReviewRecord,
    SpecRepository,
    TraceRef,
    VersionControl,
)
from sf.spec.review import (
    REVIEW_CRITERIA,
    DocumentReview,
    ensure_different_family,
    parse_review,
    review_prompt,
    review_report,
    review_report_name,
)
from sf.spec.rules import Violation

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


@dataclass(frozen=True)
class ProjectPorts:
    """프로젝트 생성이 쓰는 바깥 경계. github 이 None 이면 GitHub 단계를 건너뛴다(--no-github)."""

    repo: SpecRepository
    files: ProjectFiles
    vcs: VersionControl
    github: GitHubRepos | None


@dataclass(frozen=True)
class ProjectResult:
    """프로젝트 생성 결과: 폴더, 기록한 문서 수, GitHub 연결 결과와 주소."""

    name: str
    root: Path
    documents: int
    github: GitHubLink
    github_url: str | None


@dataclass(frozen=True)
class Impact:
    """영향 범위: 시작 항목, 닿는 항목 (ID, 종류), 코드·테스트 위치, 다시 할 작업 후보(T)."""

    item_key: str
    title: str
    items: list[tuple[str, str]]
    code: list[str]
    tests: list[str]
    tasks: list[str]


@dataclass(frozen=True)
class CheckResult:
    """명세 점검 결과와 기록한 패키지 해시·문서 수."""

    report: CheckReport
    package_hash: str
    documents: int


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


def create_project(
    ports: ProjectPorts,
    name: str,
    target: Path,
    clock: Callable[[], datetime] = _utc_now,
) -> ProjectResult:
    """템플릿을 펼치고 명세 패키지·문서 8종(draft)을 기록한 뒤 git 커밋, GitHub 비공개 저장소 순.

    폴더가 비어 있지 않거나 이름이 이미 있으면 아무것도 쓰기 전에 거부한다.
    GitHub 에 연결할 수 없어도 로컬 저장소는 남긴다 (AC-01.4).
    """
    with ports.repo.transaction():
        if not ports.files.is_empty(target):
            raise ProjectFolderNotEmpty(str(target))
        if ports.repo.find_package_id(name) is not None:
            raise ProjectNameTaken(name)
        written = ports.files.create(target, name)
        documents = _record_project(ports.repo, name, target, written, clock().isoformat())
    ports.vcs.init(target)
    ports.vcs.commit_all(target, f"{name} 프로젝트 생성 (sf new)")
    github, url = _link_github(ports.github, name, target)
    return ProjectResult(name, target, documents, github, url)


def _record_project(
    repo: SpecRepository, name: str, target: Path, written: Mapping[str, str], now: str
) -> int:
    """spec_package 1행과 docs/ 의 문서마다 spec_document 1행(draft)을 넣는다."""
    package_id = _id("package", name)
    repo.add_package(package_id, now, name, str(target))
    count = 0
    for rel in sorted(written):
        path = PurePosixPath(rel)
        if path.parent != PurePosixPath("docs") or document_kind(path.name) is None:
            continue
        doc = parse_document(path.name, written[rel])
        doc_id = _id("document", package_id, doc.kind, doc.version)
        repo.add_document(
            DocumentRecord(
                doc_id, now, package_id, doc.kind, doc.version, path.name, doc.content_hash, None
            )
        )
        count += 1
    return count


def _link_github(
    github: GitHubRepos | None, name: str, target: Path
) -> tuple[GitHubLink, str | None]:
    if github is None:
        return "skipped", None
    try:
        return "linked", github.create_private(name, target)
    except GitHubUnavailable:
        return "unavailable", None


def impact_of(
    repo: SpecRepository, package: str, item_key: str, depth: int | None = None
) -> Impact:
    """item_key 를 참조하는 항목을 추적 링크로 따라가 영향 범위를 모은다. 아무것도 쓰지 않는다.

    코드(implements)·테스트(tests) 위치는 시작 항목과 닿는 항목에서 나가는 것만 (AC-18.1).
    없는 ID 는 UnknownSpecItem.
    """
    package_id = repo.find_package_id(package)
    items = {i.key: i for i in repo.item_summaries(package_id)} if package_id else {}
    if package_id is None or item_key not in items:
        raise UnknownSpecItem(item_key)
    refs = repo.trace_refs(package_id)
    referrers: dict[str, list[str]] = {}
    for ref in refs:
        if ref.to_key is not None:
            referrers.setdefault(ref.to_key, []).append(ref.from_key)
    affected = downstream(item_key, referrers, depth)
    scope = {item_key, *affected}
    return Impact(
        item_key,
        items[item_key].title,
        [(key, items[key].kind) for key in affected],
        _locations(refs, scope, "implements"),
        _locations(refs, scope, "tests"),
        [key for key in affected if items[key].kind == "T"],
    )


def _locations(refs: Sequence[TraceRef], scope: set[str], link_kind: str) -> list[str]:
    found = {
        r.to_ref
        for r in refs
        if r.to_ref is not None and r.from_key in scope and r.link_kind == link_kind
    }
    return sorted(found)


def check_spec(
    repo: SpecRepository,
    package_name: str,
    files: Mapping[str, str],
    report_path: str = "",
    clock: Callable[[], datetime] = _utc_now,
) -> CheckResult:
    """승인된 문서 8종을 규칙 R-01~R-09 로 점검하고 spec_check 에 한 행을 남긴다.

    문서가 없거나, 공장 DB 의 그 버전과 내용이 같지 않거나(새 버전), 승인되지 않았으면
    아무것도 쓰지 않고 DocumentsNotApproved 를 낸다. 같은 버전인데 내용이 다르면
    SpecVersionConflict (BR-22). report_path 는 전체 결과 파일 위치다.
    """
    docs = {f: files[f] for f in sorted(files) if document_kind(f)}
    parsed = [(f, parse_document(f, docs[f])) for f in docs]
    with repo.transaction():
        package_id = _approved_package(repo, package_name, parsed)
        report = check_package(docs)
        digest = package_hash(docs)
        verdict = "fail" if report.violations else "pass"
        repo.add_check(
            CheckRecord(
                clock().isoformat(),
                package_id,
                digest,
                verdict,
                len(report.violations),
                report_path,
            )
        )
    return CheckResult(report, digest, len(docs))


def unapproved_documents(
    repo: SpecRepository, package_name: str, files: Mapping[str, str], names: Sequence[str]
) -> list[str]:
    """names 가운데 지금 내용 그대로 승인된 기록이 없는 문서 (T-35). 아무것도 쓰지 않는다."""
    package_id = repo.find_package_id(package_name)
    return [n for n in names if package_id is None or not _is_approved(repo, package_id, n, files)]


def _is_approved(
    repo: SpecRepository, package_id: str, name: str, files: Mapping[str, str]
) -> bool:
    if name not in files:
        return False
    doc = parse_document(name, files[name])
    stored = repo.find_document_hash(package_id, doc.kind, doc.version)
    status = repo.document_status(package_id, doc.kind, doc.version)
    return stored == doc.content_hash and status == "approved"


def _approved_package(repo: SpecRepository, package_name: str, parsed: Parsed) -> str:
    """문서 8종이 모두 그 버전 그대로 승인된 패키지의 id. 아니면 빠진 종류로 거부."""
    package_id = repo.find_package_id(package_name)
    if package_id is None:
        raise DocumentsNotApproved(list(DOCUMENT_KINDS.values()))
    approved: set[str] = set()
    for _, doc in parsed:
        stored = repo.find_document_hash(package_id, doc.kind, doc.version)
        if stored is not None and stored != doc.content_hash:
            raise SpecVersionConflict(doc.kind, doc.version)
        status = repo.document_status(package_id, doc.kind, doc.version)
        if stored is not None and status == "approved":
            approved.add(doc.kind)
    missing = [kind for kind in DOCUMENT_KINDS.values() if kind not in approved]
    if missing:
        raise DocumentsNotApproved(missing)
    return package_id


REVIEWS_DIR = "docs/reviews"
# 평가 모델의 답 상한. gpt-oss 는 생각 과정도 이 안에서 쓴다.
REVIEW_MAX_TOKENS = 8192


@dataclass(frozen=True)
class ReviewRequest:
    """평가 요청: 패키지, 프로젝트 폴더, 평가할 문서 이름, docs/ 의 문서들, 작성 모델."""

    package: str
    root_path: str
    filename: str
    files: Mapping[str, str]
    author_model: str


@dataclass(frozen=True)
class ReviewResult:
    """평가 결과. 점검 위반이 있으면 blockers 만 있고 평가는 없다."""

    filename: str
    version: str
    blockers: list[Violation]
    review: DocumentReview | None = None
    report_path: str = ""
    report_text: str = ""


def review_document(
    repo: SpecRepository,
    model: ReviewModel,
    request: ReviewRequest,
    clock: Callable[[], datetime] = _utc_now,
) -> ReviewResult:
    """작성 모델과 다른 계열의 모델로 문서를 5개 기준 평가하고 review 에 기준별로 남긴다.

    같은 계열이면 SameModelFamily(BR-06), 이 문서에 점검 위반이 있으면 묻지 않고 blockers 를
    돌려준다. 문서의 새 버전은 먼저 반입한다(같은 버전에 다른 내용이면 SpecVersionConflict).
    서버 중단(ReviewModelUnavailable)·쓸 수 없는 답(ReviewResponseInvalid)이면 기록하지 않는다.
    """
    ensure_different_family(request.author_model, model.name)
    text = request.files[request.filename]
    version = parse_document(request.filename, text).version
    blockers = review_blockers(request.files, request.filename)
    if blockers:
        return ReviewResult(request.filename, version, blockers)
    document_id = _ingested_document(repo, request, text, clock)
    answer = model.ask(review_prompt(request.filename, version, text), REVIEW_MAX_TOKENS)
    review = parse_review(answer)
    path = f"{REVIEWS_DIR}/{review_report_name(request.filename, version)}"
    records = _review_records(document_id, model.name, review, path, clock().isoformat())
    with repo.transaction():
        for record in records:
            repo.add_review(record)
        repo.mark_reviewed(document_id)
    report = review_report(request.filename, version, model.name, request.author_model, review)
    return ReviewResult(request.filename, version, [], review, path, report)


def _ingested_document(
    repo: SpecRepository, request: ReviewRequest, text: str, clock: Callable[[], datetime]
) -> str:
    """평가할 문서 버전을 반입하고(이미 있으면 그대로) 그 spec_document id 를 돌려준다."""
    ingest_package(repo, request.package, request.root_path, {request.filename: text}, clock)
    doc = parse_document(request.filename, text)
    package_id = repo.find_package_id(request.package) or ""
    return repo.document_id(package_id, doc.kind, doc.version) or ""


def _review_records(
    document_id: str, reviewer: str, review: DocumentReview, path: str, now: str
) -> list[ReviewRecord]:
    """기준마다 review 한 행 (ERD review)."""
    return [
        ReviewRecord(
            now,
            document_id,
            reviewer,
            criterion,
            review.scores[criterion],
            review.finding_count(criterion),
            path,
        )
        for criterion in REVIEW_CRITERIA
    ]


class NoReview(Exception):
    """이 문서 버전의 평가가 없다 (7-cli-spec `sf approve` 종료 3)."""

    def __init__(self, filename: str, version: str) -> None:
        self.filename = filename
        self.version = version
        super().__init__(f"{filename} {version} 의 평가가 없습니다. 먼저 sf review 를 하세요")


@dataclass(frozen=True)
class LatestReview:
    """문서 버전의 최신 평가: 평가 모델, 보고서 위치, 기준별 review id, 문서 해시."""

    filename: str
    version: str
    content_hash: str
    reviewer_model: str
    report_path: str
    review_ids: dict[str, str]


def latest_review(repo: SpecRepository, package: str, filename: str, text: str) -> LatestReview:
    """docs/ 의 문서 내용과 같은 버전의 가장 최근 평가. 없거나 내용이 바뀌었으면 NoReview."""
    doc = parse_document(filename, text)
    package_id = repo.find_package_id(package)
    document_id = repo.document_id(package_id, doc.kind, doc.version) if package_id else None
    stored = repo.find_document_hash(package_id or "", doc.kind, doc.version)
    rows = repo.reviews_of(document_id) if document_id and stored == doc.content_hash else []
    if not rows:
        raise NoReview(filename, doc.version)
    last = rows[-1]
    same_run = [
        r for r in rows if (r.created_at, r.report_path) == (last.created_at, last.report_path)
    ]
    return LatestReview(
        filename,
        doc.version,
        doc.content_hash,
        last.reviewer_model,
        last.report_path,
        {r.criterion: r.id for r in same_run},
    )


def mark_document_approved(repo: SpecRepository, package: str, filename: str, version: str) -> None:
    """승인된 문서 버전의 상태를 approved 로 (ERD §1.3)."""
    package_id = repo.find_package_id(package) or ""
    kind = document_kind(filename) or ""
    with repo.transaction():
        repo.mark_approved(repo.document_id(package_id, kind, version) or "")


QUESTIONS_DIR = "docs/questions"
# 작성 모델의 답 상한 (주 모델 문맥 16K, docs/env.md).
DRAFT_MAX_TOKENS = 8192


class DraftNeedsApproval(Exception):
    """앞 단계 문서가 승인 전이라 초안을 쓰지 않는다 (BR-03, AC-02.3, 종료 코드 3)."""

    br_id = "BR-03"

    def __init__(self, kinds: Sequence[str]) -> None:
        self.kinds = tuple(kinds)
        names = ", ".join(DOCUMENT_FILES[k] for k in self.kinds)
        super().__init__(f"앞 단계 문서가 승인되지 않았습니다: {names} (BR-03)")


class DraftNotesMissing(Exception):
    """앞 단계 문서도 메모도 없어 초안을 쓸 자료가 없다 (종료 코드 3)."""


@dataclass(frozen=True)
class DraftRequest:
    """초안 요청: 패키지, 프로젝트 폴더, 문서 종류, docs/ 의 문서들, 문서 템플릿, 메모."""

    package: str
    root_path: str
    kind: str
    files: Mapping[str, str]
    template: str
    notes: str


@dataclass(frozen=True)
class DraftResult:
    """초안 결과: 문서·버전·본문, 질문 목록(본문·위치), 점검 위반(주의)."""

    filename: str
    version: str
    text: str
    questions: tuple[DraftQuestion, ...]
    questions_path: str
    questions_text: str
    warnings: list[Violation]


def _earlier_documents(repo: SpecRepository, package: str, request: DraftRequest) -> dict[str, str]:
    """앞 단계 문서 {파일 이름: 내용}. 하나라도 그 내용 그대로 승인되지 않았으면 거부 (BR-03)."""
    chain = tuple(DOCUMENT_KINDS.values())
    package_id = repo.find_package_id(package)
    earlier: dict[str, str] = {}
    missing: list[str] = []
    for kind in chain[: chain.index(request.kind)]:
        filename = DOCUMENT_FILES[kind]
        text = request.files.get(filename)
        if text is None or package_id is None or not _approved(repo, package_id, filename, text):
            missing.append(kind)
        else:
            earlier[filename] = text
    if missing:
        raise DraftNeedsApproval(missing)
    return earlier


def _approved(repo: SpecRepository, package_id: str, filename: str, text: str) -> bool:
    doc = parse_document(filename, text)
    stored = repo.find_document_hash(package_id, doc.kind, doc.version)
    status = repo.document_status(package_id, doc.kind, doc.version)
    return stored == doc.content_hash and status == "approved"


def draft_document(
    repo: SpecRepository,
    model: ReviewModel,
    request: DraftRequest,
    clock: Callable[[], datetime] = _utc_now,
) -> DraftResult:
    """승인된 앞 단계 문서와 메모로 템플릿을 채운 초안을 새 버전으로 쓰고 draft 로 남긴다.

    앞 단계가 승인 전이면 DraftNeedsApproval(BR-03), 자료가 없으면 DraftNotesMissing.
    둘 다 모델에게 묻기 전에 거부한다. 서버 중단·쓸 수 없는 답이면 기록하지 않는다.
    점검 위반은 막지 않고 warnings 로 돌려준다(초안은 sf review 에서 다시 막힌다).
    """
    filename = DOCUMENT_FILES[request.kind]
    earlier = _earlier_documents(repo, request.package, request)
    if not earlier and not request.notes.strip():
        raise DraftNotesMissing("앞 단계 문서도 메모도 없습니다")
    current = request.files.get(filename)
    version = next_version(
        parse_document(filename, current).version if current else DEFAULT_VERSION
    )
    topics = question_topics(filename, template_sections(filename, request.template))
    prompt = draft_prompt(filename, request.template, earlier, request.notes, topics)
    draft = parse_draft(model.ask(prompt, DRAFT_MAX_TOKENS), filename, request.template, version)
    warnings = review_blockers({**earlier, filename: draft.text}, filename)
    ingest_package(repo, request.package, request.root_path, {filename: draft.text}, clock)
    path = f"{QUESTIONS_DIR}/{request.kind}.md"
    return DraftResult(
        filename,
        version,
        draft.text,
        draft.questions,
        path,
        questions_report(filename, version, draft.questions),
        warnings,
    )
