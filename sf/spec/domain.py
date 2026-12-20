"""명세 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-08: 명세 문서 파서와 ID 추출 (F-04, PRD §1.1·§6.1·§6.2, BR-22).
T-07: 프로젝트 생성 거부 규칙 (F-01, WF-F01, 7-cli-spec `sf new`).
T-33: 추적 링크를 따라 하류로 닿는 항목 찾기 (F-18, AC-18.1, WF-F10).
T-09: 명세 점검 check_package (F-04, AC-04.1~04.3). 규칙 등록표는 sf.spec.rules.
T-11: 평가를 막는 점검 위반 review_blockers (F-03). 평가 규칙은 sf.spec.review.
순수 함수만 둔다. 표준 라이브러리 외 의존 없음.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sf.spec import review as _review
from sf.spec.rules import (
    Citation,
    Definition,
    PackageView,
    is_fence,
    json_pointer,
    run_rules,
    swagger_operations,
)
from sf.spec.rules import (
    Violation as Violation,  # 점검 결과 타입을 domain 에서도 쓰게 다시 내보낸다
)

DOCUMENT_KINDS: dict[str, str] = {
    "1-domain-definition.md": "domain",
    "2-PRD.md": "prd",
    "3-user-scenario.md": "scenario",
    "4-wireframes.md": "wireframe",
    "5-architecture.md": "architecture",
    "6-erd.md": "erd",
    "7-swagger.json": "swagger",
    "8-plan.md": "plan",
}
DOCUMENT_FILES: dict[str, str] = {kind: name for name, kind in DOCUMENT_KINDS.items()}
DEFAULT_VERSION = "v0"

# PRD §1.1 명세 ID 8종. 앞뒤가 영숫자이면 ID가 아니다(NFR-15 → FR-15, ENT-07 → T-07 오인 방지).
_ID = r"(?<![A-Za-z0-9_-])(?:BR|FR|US|SC|WF|ENT|API|T)-\d+(?![0-9A-Za-z_])"
ID_RE = re.compile(_ID)
_BOLD_DEF_RE = re.compile(r"\*\*(" + _ID + r")\*\*")
_PLAN_DEF_RE = re.compile(r"^- \[[ xX]\] (" + _ID + r")")
_VERSION_ROW_RE = re.compile(r"^\|\s*버전(?:·상태)?\s*\|\s*([^|\s]+)")


class SpecVersionConflict(Exception):
    """같은 버전인데 내용이 다르다. 버전을 올려야 한다 (BR-22)."""

    def __init__(self, kind: str, version: str) -> None:
        self.kind = kind
        self.version = version
        super().__init__(f"{kind} 문서 {version}: 같은 버전인데 내용이 다르다. 버전을 올려야 한다")


class DocumentsNotApproved(Exception):
    """승인되지 않았거나 없는 문서가 있어 점검하지 않는다 (WF-F02, BR-05, 종료 코드 3)."""

    def __init__(self, kinds: Sequence[str]) -> None:
        self.kinds = tuple(kinds)
        names = ", ".join(DOCUMENT_FILES.get(k, k) for k in self.kinds)
        super().__init__(f"승인되지 않은 문서가 있습니다: {names}")


# PRD §1.1 명세 ID 순서. 영향 범위는 이 순서, 같은 종류는 번호 순으로 보인다 (WF-F10).
KIND_ORDER = ("BR", "FR", "US", "SC", "WF", "ENT", "API", "T")


class UnknownSpecItem(Exception):
    """명세 패키지에 없는 ID다 (7-cli-spec `sf impact` 종료 3)."""

    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(f"명세 항목이 없습니다: {key}")


GitHubLink = Literal["linked", "unavailable", "skipped"]


class ProjectFolderNotEmpty(Exception):
    """만들 폴더가 이미 있고 비어 있지 않다 (WF-F01)."""

    def __init__(self, path: str) -> None:
        self.path = path
        super().__init__(f"이미 있는 폴더입니다: {path}")


class ProjectNameTaken(Exception):
    """같은 이름의 명세 패키지가 이미 있다 (7-cli-spec `sf new`, ERD spec_package.name 유일)."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"이미 등록된 프로젝트 이름입니다: {name}")


@dataclass(frozen=True)
class ParsedItem:
    """문서에서 정의된 ID 하나 (ERD spec_item)."""

    key: str
    kind: str
    title: str
    line: int | None
    content_hash: str


@dataclass(frozen=True)
class ParsedRef:
    """정의 → 참조 ID (ERD trace_link)."""

    from_key: str
    to_key: str
    link_kind: str
    source: str
    line: int | None = None


@dataclass(frozen=True)
class ParsedDocument:
    """문서 하나의 파싱 결과 (ERD spec_document)."""

    kind: str
    version: str
    content_hash: str
    items: tuple[ParsedItem, ...]
    refs: tuple[ParsedRef, ...]


def document_kind(filename: str) -> str | None:
    """파일명 → spec_document.kind. 8종이 아니면 None (F-04)."""
    return DOCUMENT_KINDS.get(filename)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _id_kind(key: str) -> str:
    return key.rsplit("-", 1)[0]


def parse_document(filename: str, text: str) -> ParsedDocument:
    """문서 하나에서 정의 ID와 상호 참조를 뽑는다. 같은 입력은 같은 결과 (BR-22)."""
    kind = document_kind(filename)
    if kind is None:
        raise ValueError(f"명세 문서가 아니다: {filename}")
    if kind == "swagger":
        items, refs, version = _parse_swagger(text)
    else:
        items, refs = _parse_markdown(text.splitlines(), plan=kind == "plan")
        version = _markdown_version(text.splitlines())
    return ParsedDocument(kind, version, _sha256(text), items, refs)


def _markdown_version(lines: list[str]) -> str:
    """머리 표(첫 `## ` 앞)의 `버전`·`버전·상태` 행 첫 토큰. 없으면 v0."""
    for line in lines:
        if line.startswith("## "):
            break
        match = _VERSION_ROW_RE.match(line.strip())
        if match:
            return match.group(1)
    return DEFAULT_VERSION


def _definition(line: str, plan: bool) -> tuple[str, str] | None:
    """정의 줄이면 (ID, 제목). 굵은 ID, 실행계획은 체크박스 T 줄도 (PRD §6.1)."""
    match = _BOLD_DEF_RE.search(line)
    if match is None and plan:
        match = _PLAN_DEF_RE.match(line)
    if match is None:
        return None
    rest = line[match.end() :]
    if line.lstrip().startswith("|"):
        cells = [c.strip() for c in rest.split("|")]
        title = next((c for c in cells if c), "")
    else:
        title = rest.strip(" \t:|")
    return match.group(1), title


@dataclass
class _Block:
    key: str
    title: str
    line: int
    lines: list[str]
    refs: list[tuple[str, int]]


def _blocks(lines: list[str], plan: bool) -> Iterator[_Block]:
    """정의 줄부터 다음 정의 줄 앞까지를 한 블록으로. 첫 정의 앞은 버린다.

    코드 블록 안의 정의 모양은 정의가 아니다(본문으로 블록에 남고 인용은 센다).
    """
    current: _Block | None = None
    in_code = False
    for number, line in enumerate(lines, start=1):
        fence = is_fence(line)
        found = None if in_code or fence else _definition(line, plan)
        in_code ^= fence
        if found is not None:
            if current is not None:
                yield current
            current = _Block(found[0], found[1], number, [], [])
        if current is not None:
            current.lines.append(line)
            current.refs.extend((m.group(0), number) for m in ID_RE.finditer(line))
    if current is not None:
        yield current


def _unique_refs(
    pairs: Iterable[tuple[str, str, int | None]], link_kind: str, source: str
) -> tuple[ParsedRef, ...]:
    """자기참조를 빼고 중복은 하나로(처음 나온 줄), 처음 나온 순서대로."""
    seen: dict[tuple[str, str], int | None] = {}
    for from_key, to_key, line in pairs:
        if from_key != to_key:
            seen.setdefault((from_key, to_key), line)
    return tuple(ParsedRef(f, t, link_kind, source, line) for (f, t), line in seen.items())


def _block_refs(blocks: Iterable[_Block]) -> tuple[ParsedRef, ...]:
    pairs = ((b.key, ref, line) for b in blocks for ref, line in b.refs)
    return _unique_refs(pairs, "derives", "document")


def _parse_markdown(
    lines: list[str], plan: bool
) -> tuple[tuple[ParsedItem, ...], tuple[ParsedRef, ...]]:
    blocks = list(_blocks(lines, plan))
    items = tuple(
        ParsedItem(b.key, _id_kind(b.key), b.title, b.line, _sha256("\n".join(b.lines)))
        for b in blocks
    )
    return items, _block_refs(blocks)


def _swagger_definitions(
    spec: dict[str, Any],
) -> Iterator[tuple[str, str, dict[str, Any], list[str]]]:
    """(JSON 포인터, operationId, 오퍼레이션, x-req 의 ID) — operationId 가 ID 인 것만."""
    for pointer, op in swagger_operations(spec):
        key = op.get("operationId")
        if isinstance(key, str) and ID_RE.fullmatch(key):
            reqs = op.get("x-req", [])
            yield pointer, key, op, [r for r in reqs if isinstance(r, str) and ID_RE.fullmatch(r)]


def _parse_swagger(
    text: str,
) -> tuple[tuple[ParsedItem, ...], tuple[ParsedRef, ...], str]:
    """operationId 가 정의, summary 가 제목, x-req 가 realizes 참조 (PRD §6.2)."""
    spec = json.loads(text)
    items: list[ParsedItem] = []
    pairs: list[tuple[str, str, int | None]] = []
    for _, key, op, reqs in _swagger_definitions(spec):
        body = json.dumps(op, sort_keys=True, ensure_ascii=False)
        items.append(
            ParsedItem(key, _id_kind(key), str(op.get("summary", "")), None, _sha256(body))
        )
        pairs.extend((key, r, None) for r in reqs)
    info = spec.get("info")
    version = info.get("version") if isinstance(info, dict) else None
    version = str(version) if version else DEFAULT_VERSION
    return tuple(items), _unique_refs(pairs, "realizes", "x_req"), version


def item_order(key: str) -> tuple[int, int, str]:
    """ID 종류 순서(PRD §1.1), 같은 종류는 번호 순."""
    kind, _, number = key.rpartition("-")
    rank = KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER)
    return rank, int(number) if number.isdigit() else 0, key


def downstream(start: str, referrers: Mapping[str, Sequence[str]], depth: int | None) -> list[str]:
    """start 를 참조하는 항목을 거꾸로 따라가 닿는 항목들. 시작 항목은 빼고 순환에도 끝난다.

    referrers 는 "to → 그것을 참조하는 from 목록"이다. depth 가 None 이면 끝까지 따라간다.
    """
    seen = {start}
    frontier = [start]
    level = 0
    while frontier and (depth is None or level < depth):
        level += 1
        reached: list[str] = []
        for key in frontier:
            new = [ref for ref in referrers.get(key, ()) if ref not in seen]
            seen.update(new)
            reached.extend(new)
        frontier = reached
    seen.discard(start)
    return sorted(seen, key=item_order)


# ---------------------------------------------------------------- 명세 점검 (T-09, F-04)


@dataclass(frozen=True)
class CheckReport:
    """명세 점검 결과: 정렬된 위반, 위반 없는 규칙 ID, 정의 항목 수, 항목 간 링크 수."""

    violations: list[Violation]
    rules_passed: list[str]
    item_count: int
    link_count: int


def _rule_block(lines: list[str]) -> tuple[str, ...]:
    """정의 블록을 다음 제목(`#`, 코드 블록 밖) 앞에서 끊는다."""
    kept = lines[:1]
    in_code = False
    for line in lines[1:]:
        if not in_code and line.startswith("#"):
            break
        in_code ^= is_fence(line)
        kept.append(line)
    return tuple(kept)


def _markdown_view(name: str, text: str) -> tuple[list[Definition], list[Citation]]:
    blocks = list(_blocks(text.splitlines(), plan=document_kind(name) == "plan"))
    definitions = [Definition(b.key, name, b.line, _rule_block(b.lines)) for b in blocks]
    citations = [Citation(r.from_key, r.to_key, name, r.line) for r in _block_refs(blocks)]
    return definitions, citations


def _swagger_view(name: str, spec: dict[str, Any]) -> tuple[list[Definition], list[Citation]]:
    definitions: list[Definition] = []
    citations: dict[tuple[str, str], Citation] = {}
    for pointer, key, _, reqs in _swagger_definitions(spec):
        definitions.append(Definition(key, name, pointer))
        for req in reqs:
            if req != key:
                where = pointer + json_pointer("x-req")
                citations.setdefault((key, req), Citation(key, req, name, where))
    return definitions, list(citations.values())


def package_view(docs: Mapping[str, str]) -> PackageView:
    """문서 8종(파일명 → 본문)을 점검 입력으로. 문서 순서(파일명 순)라 넘기는 순서와 무관하다."""
    definitions: list[Definition] = []
    citations: list[Citation] = []
    swagger: dict[str, Any] = {}
    texts: dict[str, str] = {}
    for name in sorted(docs):
        kind = document_kind(name)
        if kind is None:
            continue
        texts[kind] = docs[name]
        if kind == "swagger":
            swagger = json.loads(docs[name])
            found = _swagger_view(name, swagger)
        else:
            found = _markdown_view(name, docs[name])
        definitions.extend(found[0])
        citations.extend(found[1])
    return PackageView(DOCUMENT_FILES, texts, tuple(definitions), tuple(citations), swagger)


def check_package(docs: Mapping[str, str]) -> CheckReport:
    """규칙 R-01~R-09 로 명세 패키지를 점검한다. 같은 입력이면 같은 결과 (AC-04.3)."""
    view = package_view(docs)
    violations, passed = run_rules(view)
    return CheckReport(violations, passed, len(view.defined), len(view.links))


def package_hash(docs: Mapping[str, str]) -> str:
    """명세 패키지 해시: 문서 8종의 (파일명, 내용 해시)를 파일명 순으로 이은 SHA-256."""
    parts = (f"{name}:{_sha256(docs[name])}" for name in sorted(docs) if document_kind(name))
    return _sha256("\n".join(parts))


def review_blockers(docs: Mapping[str, str], filename: str) -> list[Violation]:
    """문서 평가를 막는 이 문서의 점검 위반 (F-03, 7-cli-spec `sf review` 종료 1)."""
    return _review.review_blockers(
        docs,
        filename,
        tuple(DOCUMENT_KINDS.values()),
        document_kind,
        lambda prefix: list(check_package(prefix).violations),
    )


def excerpt(docs: Mapping[str, str], keys: Sequence[str]) -> str:
    """관련 ID 의 정의 블록만 문서 순서대로 모은다 (AC-06.2). 없는 ID 는 건너뛴다.

    스웨거 API 는 블록이 없어 그 operation JSON 을 붙인다.
    """
    pkg = package_view(docs)
    wanted = set(keys)
    parts = []
    for definition in pkg.defined.values():
        if definition.key not in wanted:
            continue
        body = "\n".join(definition.block).strip() or _operation_json(pkg, definition.key)
        parts.append(f"### {definition.file} · {definition.key}\n{body}")
    return "\n\n".join(parts)


def screen_excerpt(docs: Mapping[str, str], keys: Sequence[str]) -> str:
    """관련 WF-xx 의 와이어프레임 본문 절만 모은다 (T-22, AC-06.2).

    excerpt 는 ID 를 정의한 표의 한 줄만 준다. 화면의 구성·동작·오류 문구는 그 ID 를 제목에 쓴
    절에 있으므로, 같은 수준의 다음 제목 앞까지 통째로 꺼낸다.
    """
    texts = [docs[name] for name in sorted(docs) if document_kind(name) == "wireframe"]
    wanted = [key for key in dict.fromkeys(keys) if _id_kind(key) == "WF"]
    sections = [_heading_section(text.splitlines(), key) for text in texts for key in wanted]
    return "\n\n".join(section for section in sections if section)


def _heading_section(lines: Sequence[str], key: str) -> str:
    named = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(key)}(?![A-Za-z0-9_-])")
    found: list[str] = []
    depth, in_code = 0, False
    for line in lines:
        in_code ^= is_fence(line)
        heading = None if in_code else re.match(r"(#{2,6})\s", line)
        if heading and depth and len(heading[1]) <= depth:
            break
        if heading and not depth and named.search(line):
            depth = len(heading[1])
        if depth:
            found.append(line)
    return "\n".join(found).strip()


def _operation_json(pkg: PackageView, key: str) -> str:
    for _, op in swagger_operations(pkg.swagger):
        if op.get("operationId") == key:
            return json.dumps(op, ensure_ascii=False, indent=2)
    return ""
