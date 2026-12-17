"""명세 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-08: 명세 문서 파서와 ID 추출 (F-04, PRD §1.1·§6.1·§6.2, BR-22).
T-07: 프로젝트 생성 거부 규칙 (F-01, WF-F01, 7-cli-spec `sf new`).
순수 함수만 둔다. 표준 라이브러리 외 의존 없음.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Literal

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
    refs: list[str]


def _blocks(lines: list[str], plan: bool) -> Iterator[_Block]:
    """정의 줄부터 다음 정의 줄 앞까지를 한 블록으로. 첫 정의 앞은 버린다."""
    current: _Block | None = None
    for number, line in enumerate(lines, start=1):
        found = _definition(line, plan)
        if found is not None:
            if current is not None:
                yield current
            current = _Block(found[0], found[1], number, [], [])
        if current is not None:
            current.lines.append(line)
            current.refs.extend(m.group(0) for m in ID_RE.finditer(line))
    if current is not None:
        yield current


def _unique_refs(
    pairs: Iterable[tuple[str, str]], link_kind: str, source: str
) -> tuple[ParsedRef, ...]:
    """자기참조를 빼고 중복은 하나로, 처음 나온 순서대로."""
    seen: dict[tuple[str, str], None] = {}
    for from_key, to_key in pairs:
        if from_key != to_key:
            seen.setdefault((from_key, to_key), None)
    return tuple(ParsedRef(f, t, link_kind, source) for f, t in seen)


def _parse_markdown(
    lines: list[str], plan: bool
) -> tuple[tuple[ParsedItem, ...], tuple[ParsedRef, ...]]:
    blocks = list(_blocks(lines, plan))
    items = tuple(
        ParsedItem(b.key, _id_kind(b.key), b.title, b.line, _sha256("\n".join(b.lines)))
        for b in blocks
    )
    pairs = ((b.key, ref) for b in blocks for ref in b.refs)
    return items, _unique_refs(pairs, "derives", "document")


def _operations(spec: dict[str, Any]) -> Iterator[dict[str, Any]]:
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return
    for path_item in paths.values():
        if isinstance(path_item, dict):
            yield from (op for op in path_item.values() if isinstance(op, dict))


def _parse_swagger(
    text: str,
) -> tuple[tuple[ParsedItem, ...], tuple[ParsedRef, ...], str]:
    """operationId 가 정의, summary 가 제목, x-req 가 realizes 참조 (PRD §6.2)."""
    spec = json.loads(text)
    items: list[ParsedItem] = []
    pairs: list[tuple[str, str]] = []
    for op in _operations(spec):
        key = op.get("operationId")
        if not isinstance(key, str) or not ID_RE.fullmatch(key):
            continue
        body = json.dumps(op, sort_keys=True, ensure_ascii=False)
        items.append(
            ParsedItem(key, _id_kind(key), str(op.get("summary", "")), None, _sha256(body))
        )
        reqs = op.get("x-req", [])
        pairs.extend((key, r) for r in reqs if isinstance(r, str) and ID_RE.fullmatch(r))
    info = spec.get("info")
    version = info.get("version") if isinstance(info, dict) else None
    version = str(version) if version else DEFAULT_VERSION
    return tuple(items), _unique_refs(pairs, "realizes", "x_req"), version
