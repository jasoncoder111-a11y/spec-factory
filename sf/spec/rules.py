"""명세 점검 규칙 R-01~R-09 (T-09, F-04, AC-04.1~04.3, PRD §6.3, BR-05).

규칙은 등록표 RULES 에 (ID, 이름, 함수)로 붙인다. 새 규칙은 함수와 항목 하나를 더한다
(아키텍처 §2.1 O). 입력은 domain 이 문서에서 만든 PackageView 이고, 순수 함수만 둔다.
같은 입력이면 같은 결과다 (AC-04.3).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

# 위반 위치: 마크다운은 1부터 세는 줄 번호, 스웨거는 JSON 포인터, 위치가 없으면 None.
Line = int | str | None

_FENCES = ("```", "~~~")
_CHECKBOX_RE = re.compile(r"^\s*[-*] \[[ xX]\]")
_TASK_KEY_RE = re.compile(r"\bT-\d+\b")
_ENT_KEY_RE = re.compile(r"\bENT-\d+\b")
_WF_KEY_RE = re.compile(r"\bWF-\d+\b")
_AREA_RE = re.compile(r"영역:\s*([a-z]+)")
_DEPENDS_RE = re.compile(r"의존:\s*([^·\n]*)")
_MANY_TO_MANY_RE = re.compile(r"\}[o|](?:--|\.\.)[o|]\{")
_BUSINESS_API_RE = re.compile(r"API-\d+")
_SCHEMA_PREFIX = "#/components/schemas/"
_DERIVED = "파생"
_COLUMN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[_.][A-Za-z0-9]+)+")
_BR_EVIDENCE = ("제약조건", "검증 코드", "테스트")
_TASK_RELATED_KINDS = frozenset({"FR", "US", "API", "ENT"})
_BACKEND_AREAS = frozenset({"be", "db"})
_TECH_DOCS = ("prd", "architecture", "plan")


@dataclass(frozen=True)
class Violation:
    """규칙 위반 하나: 규칙 ID, 파일, 위치, 한 줄 설명, 관련 ID (AC-04.2)."""

    rule: str
    file: str
    line: Line
    message: str
    ref: str | None = None


@dataclass(frozen=True)
class Definition:
    """정의 하나. block 은 정의 줄부터 다음 정의·제목 앞까지의 줄이다(스웨거는 비어 있다)."""

    key: str
    file: str
    line: Line
    block: tuple[str, ...] = ()


@dataclass(frozen=True)
class Citation:
    """정의 from_key 의 블록에서 to_key 를 인용한 곳."""

    from_key: str
    to_key: str
    file: str
    line: Line


@dataclass(frozen=True)
class PackageView:
    """점검 입력: 문서 종류별 파일명·본문, 문서 순서대로의 정의·인용, 스웨거 JSON."""

    files: Mapping[str, str]
    texts: Mapping[str, str]
    definitions: tuple[Definition, ...]
    citations: tuple[Citation, ...]
    swagger: Mapping[str, Any] = field(default_factory=dict)

    @cached_property
    def defined(self) -> dict[str, Definition]:
        """ID → 첫 정의."""
        first: dict[str, Definition] = {}
        for definition in self.definitions:
            first.setdefault(definition.key, definition)
        return first

    @cached_property
    def partners(self) -> dict[str, set[str]]:
        """ID → 어느 방향이든 인용으로 이어진 ID."""
        linked: dict[str, set[str]] = {}
        for c in self.citations:
            linked.setdefault(c.from_key, set()).add(c.to_key)
            linked.setdefault(c.to_key, set()).add(c.from_key)
        return linked

    @cached_property
    def links(self) -> set[tuple[str, str]]:
        """정의된 항목끼리의 (from, to) 인용."""
        return {
            (c.from_key, c.to_key)
            for c in self.citations
            if c.from_key in self.defined and c.to_key in self.defined
        }

    def of_kind(self, kind: str) -> list[Definition]:
        return [d for d in self.defined.values() if id_kind(d.key) == kind]

    def linked_to(self, key: str, kind: str) -> bool:
        return any(id_kind(p) == kind for p in self.partners.get(key, ()))


Rule = Callable[[PackageView], Iterable[Violation]]


def id_kind(key: str) -> str:
    """ID 의 종류 접두어 (FR-01 → FR)."""
    return key.rsplit("-", 1)[0]


def is_fence(line: str) -> bool:
    """코드 블록을 여닫는 줄."""
    return line.lstrip().startswith(_FENCES)


def json_pointer(*parts: str) -> str:
    """RFC 6901 JSON 포인터."""
    return "".join("/" + p.replace("~", "~0").replace("/", "~1") for p in parts)


def swagger_operations(spec: Mapping[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """(JSON 포인터, 오퍼레이션) 을 문서 순서대로."""
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return
    for path, item in paths.items():
        if isinstance(item, dict):
            for method, op in item.items():
                if isinstance(op, dict):
                    yield json_pointer("paths", str(path), str(method)), op


def _code_lines(text: str, language: str) -> Iterator[tuple[int, str]]:
    """```language 코드 블록 안의 (줄 번호, 줄)."""
    inside: str | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        if is_fence(line):
            inside = line.strip().lstrip("`~").strip() if inside is None else None
        elif inside == language:
            yield number, line


def _has_checkbox(lines: Iterable[str]) -> bool:
    return any(_CHECKBOX_RE.match(line) for line in lines)


def _violation(rule: str, d: Definition, message: str) -> Violation:
    return Violation(rule, d.file, d.line, message, d.key)


# ---------------------------------------------------------------- R-01


def _r01(pkg: PackageView) -> Iterator[Violation]:
    """ID 는 한 곳에서만 정의되고, 인용한 ID 는 모두 정의가 있다."""
    for d in pkg.definitions:
        first = pkg.defined[d.key]
        if first is not d:
            yield _violation(
                "R-01", d, f"{d.key} 가 또 정의됨 (처음 정의 {first.file}:{first.line})"
            )
    for c in pkg.citations:
        if c.to_key not in pkg.defined:
            message = f"{c.from_key} 가 인용한 {c.to_key} 의 정의가 없음"
            yield Violation("R-01", c.file, c.line, message, c.to_key)


# ---------------------------------------------------------------- R-02·R-03·R-04


def _r02(pkg: PackageView) -> Iterator[Violation]:
    """FR 은 US 와 이어지고, US 는 체크리스트가 있다."""
    for d in pkg.of_kind("FR"):
        if not pkg.linked_to(d.key, "US"):
            yield _violation("R-02", d, f"{d.key} 가 어느 US 와도 연결되지 않음")
    for d in pkg.of_kind("US"):
        if not _has_checkbox(d.block):
            yield _violation("R-02", d, f"{d.key} 에 체크리스트(체크박스)가 없음")


def _r03(pkg: PackageView) -> Iterator[Violation]:
    """US 는 SC 에 등장한다."""
    for d in pkg.of_kind("US"):
        if not pkg.linked_to(d.key, "SC"):
            yield _violation("R-03", d, f"{d.key} 가 어느 SC 에도 등장하지 않음")


def _r04(pkg: PackageView) -> Iterator[Violation]:
    """WF 는 US 와 이어지고 화면 흐름(mermaid `-->` 줄)에 나온다."""
    text = pkg.texts.get("wireframe", "")
    in_flow = {
        key
        for _, line in _code_lines(text, "mermaid")
        if "-->" in line
        for key in _WF_KEY_RE.findall(line)
    }
    for d in pkg.of_kind("WF"):
        if not pkg.linked_to(d.key, "US"):
            yield _violation("R-04", d, f"{d.key} 가 어느 US 에도 연결되지 않음")
        if d.key not in in_flow:
            yield _violation("R-04", d, f"{d.key} 가 화면 흐름에서 다른 화면과 이어지지 않음")


# ---------------------------------------------------------------- R-05


def _refs_in(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _refs_in(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs_in(value)


def _business_operations(pkg: PackageView) -> Iterator[tuple[str, str, dict[str, Any]]]:
    for pointer, op in swagger_operations(pkg.swagger):
        key = op.get("operationId")
        if isinstance(key, str) and _BUSINESS_API_RE.fullmatch(key):
            yield pointer, key, op


def _data_parts(op: Mapping[str, Any]) -> Iterator[object]:
    """오퍼레이션에서 업무 데이터가 오가는 부분: 2xx 응답과 나머지(요청). 오류 응답은 뺀다."""
    for key, value in op.items():
        if key == "responses" and isinstance(value, dict):
            yield from (v for code, v in value.items() if str(code).startswith("2"))
        else:
            yield value


def _used_schemas(pkg: PackageView) -> list[str]:
    """업무 API 가 요청·정상 응답에서 $ref 로 닿는 스키마 이름 (스키마 안의 $ref 도 따라간다)."""
    schemas = pkg.swagger.get("components", {}).get("schemas", {})
    todo = [
        r
        for _, _, op in _business_operations(pkg)
        for part in _data_parts(op)
        for r in _refs_in(part)
    ]
    seen: set[str] = set()
    while todo:
        ref = todo.pop()
        name = ref.removeprefix(_SCHEMA_PREFIX)
        if ref.startswith(_SCHEMA_PREFIX) and name not in seen and name in schemas:
            seen.add(name)
            todo.extend(_refs_in(schemas[name]))
    return sorted(seen)


def _in_text(word: str, text: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", text) is not None


def _explained(name: str, prop: object, erd_text: str) -> bool:
    """필드가 ERD 속성(이름이 단어로 나오거나 설명이 ERD 열을 가리킴)이나 파생 값으로 설명된다.

    $ref·$ref 배열 필드는 가리키는 스키마를 따로 점검하므로 이름은 보지 않는다.
    """
    if _in_text(name, erd_text):
        return True
    if not isinstance(prop, dict):
        return False
    if "$ref" in prop or (isinstance(prop.get("items"), dict) and "$ref" in prop["items"]):
        return True
    description = str(prop.get("description", ""))
    columns = _COLUMN_RE.findall(description)
    return _DERIVED in description or any(
        all(_in_text(part, erd_text) for part in column.split(".")) for column in columns
    )


def _r05(pkg: PackageView) -> Iterator[Violation]:
    """업무 API 는 x-req 로 FR 에 이어지고, 쓰는 스키마의 필드는 ERD 에 있다."""
    swagger = pkg.files["swagger"]
    for pointer, key, op in _business_operations(pkg):
        reqs = op.get("x-req", [])
        if not any(isinstance(r, str) and id_kind(r) == "FR" for r in reqs):
            message = f"{key} 의 x-req 에 FR 이 없음"
            yield Violation("R-05", swagger, pointer + "/x-req", message, key)
    erd_text = pkg.texts.get("erd", "")
    erd = pkg.files["erd"]
    schemas = pkg.swagger.get("components", {}).get("schemas", {})
    for name in _used_schemas(pkg):
        properties = schemas[name].get("properties", {})
        for prop, body in properties.items() if isinstance(properties, dict) else ():
            if not _explained(prop, body, erd_text):
                where = json_pointer("components", "schemas", name, "properties", prop)
                yield Violation("R-05", swagger, where, f"{name} 필드 {prop} 이 {erd} 에 없음")


# ---------------------------------------------------------------- R-06


def _r06(pkg: PackageView) -> Iterator[Violation]:
    """ENT 는 API 나 BR 에서 쓰이고, erDiagram 에 M:N 관계가 없다."""
    in_api = {
        key
        for _, op in swagger_operations(pkg.swagger)
        for key in _ENT_KEY_RE.findall(json.dumps(op, ensure_ascii=False))
    }
    for d in pkg.of_kind("ENT"):
        used = d.key in in_api or pkg.linked_to(d.key, "API") or pkg.linked_to(d.key, "BR")
        if not used:
            yield _violation("R-06", d, f"{d.key} 가 어느 API 나 BR 에서도 쓰이지 않음")
    erd = pkg.files["erd"]
    for number, line in _code_lines(pkg.texts.get("erd", ""), "mermaid"):
        if _MANY_TO_MANY_RE.search(line):
            message = f"M:N 관계는 관계 테이블로 풀어야 함: {line.strip()}"
            yield Violation("R-06", erd, number, message)


# ---------------------------------------------------------------- R-07


def _r07(pkg: PackageView) -> Iterator[Violation]:
    """BR 은 제약조건·검증 코드·테스트 중 무엇으로 구현될지 적혀 있다."""
    for d in pkg.of_kind("BR"):
        text = "\n".join(d.block)
        if not any(word in text for word in _BR_EVIDENCE):
            yield _violation("R-07", d, f"{d.key} 에 제약조건·검증 코드·테스트 중 아무것도 없음")


# ---------------------------------------------------------------- R-08


def _depends(d: Definition) -> list[str]:
    found = (_DEPENDS_RE.search(line) for line in d.block)
    return [key for m in found if m for key in _TASK_KEY_RE.findall(m.group(1))]


def _area(d: Definition) -> str | None:
    found = (_AREA_RE.search(line) for line in d.block)
    return next((m.group(1) for m in found if m), None)


def _reach(start: str, graph: Mapping[str, list[str]]) -> set[str]:
    """start 에서 의존을 따라 닿는 작업 (start 자신은 순환일 때만)."""
    seen: set[str] = set()
    todo = list(graph.get(start, ()))
    while todo:
        key = todo.pop()
        if key not in seen:
            seen.add(key)
            todo.extend(graph.get(key, ()))
    return seen


def _task_shape(pkg: PackageView, d: Definition) -> Iterator[Violation]:
    if not _has_checkbox(d.block[1:]):
        yield _violation("R-08", d, f"{d.key} 에 완료 조건 체크박스가 없음")
    cited = {c.to_key for c in pkg.citations if c.from_key == d.key}
    if not any(id_kind(key) in _TASK_RELATED_KINDS for key in cited):
        yield _violation("R-08", d, f"{d.key} 에 관련 ID(FR·US·API·ENT)가 없음")


def _task_order(pkg: PackageView, tasks: list[Definition]) -> Iterator[Violation]:
    graph = {d.key: [k for k in _depends(d) if k in pkg.defined] for d in tasks}
    areas = {d.key: _area(d) for d in tasks}
    for d in tasks:
        reach = _reach(d.key, graph)
        if d.key in reach:
            yield _violation("R-08", d, f"{d.key} 가 선행 관계 순환에 들어 있음")
        fronts = sorted(k for k in reach if areas.get(k) == "fe")
        if areas[d.key] in _BACKEND_AREAS and fronts:
            message = f"{d.key}({areas[d.key]}) 가 fe 작업 {', '.join(fronts)} 에 의존함"
            yield _violation("R-08", d, message)


def _task_citations(pkg: PackageView, tasks: list[Definition]) -> Iterator[Violation]:
    homes = {"API": "swagger", "ENT": "erd"}
    keys = {d.key for d in tasks}
    for c in pkg.citations:
        home = homes.get(id_kind(c.to_key))
        if c.from_key not in keys or home is None:
            continue
        found = pkg.defined.get(c.to_key)
        if found is None or found.file != pkg.files[home]:
            message = (
                f"{c.from_key} 가 인용한 {c.to_key} 가 {pkg.files[home]} 에 정의되어 있지 않음"
            )
            yield Violation("R-08", c.file, c.line, message, c.to_key)


def _r08(pkg: PackageView) -> Iterator[Violation]:
    """T 는 완료 조건·관련 ID 가 있고, 순환·fe 선행이 없고, 인용한 API·ENT 가 정의돼 있다."""
    tasks = pkg.of_kind("T")
    for d in tasks:
        yield from _task_shape(pkg, d)
    yield from _task_order(pkg, tasks)
    yield from _task_citations(pkg, tasks)


# ---------------------------------------------------------------- R-09


def _first(pattern: re.Pattern[str], text: str) -> tuple[str, int | None]:
    """첫 등장의 (값, 줄 번호). 없으면 ("", None)."""
    for number, line in enumerate(text.splitlines(), start=1):
        match = pattern.search(line)
        if match:
            return (match.group(1) if match.groups() else match.group(0)), number
    return "", None


def _tech_mismatch(pkg: PackageView, tech: str, pattern: re.Pattern[str]) -> Iterator[Violation]:
    found = {kind: _first(pattern, pkg.texts.get(kind, "")) for kind in _TECH_DOCS}
    values = [found[kind][0] for kind in _TECH_DOCS]
    present = [v for v in values if v]
    if len(present) == len(values) and len(set(present)) == 1:
        return
    expected = max(present, key=present.count) if present else ""
    for kind in _TECH_DOCS:
        value, line = found[kind]
        if value and value == expected:
            continue
        shown = f"{tech} {value}" if value else f"{tech} 표기 없음"
        message = f"기술 스택 불일치: {shown} (다른 문서: {tech} {expected or '표기 없음'})"
        yield Violation("R-09", pkg.files[kind], line, message)


def _r09(pkg: PackageView) -> Iterator[Violation]:
    """PRD·아키텍처·실행계획의 Python·Django 첫 버전이 같고 SQLite 가 모두에 있다."""
    for tech in ("Python", "Django"):
        yield from _tech_mismatch(pkg, tech, re.compile(rf"{tech}\s+(\d+(?:\.\d+)+)"))
    sqlite = re.compile(r"SQLite")
    for kind in _TECH_DOCS:
        if not _first(sqlite, pkg.texts.get(kind, ""))[0]:
            yield Violation("R-09", pkg.files[kind], None, "기술 스택 불일치: SQLite 표기 없음")


# ---------------------------------------------------------------- 등록표

RULES: tuple[tuple[str, str, Rule], ...] = (
    ("R-01", "ID 정의·인용", _r01),
    ("R-02", "FR→US, US 체크리스트", _r02),
    ("R-03", "US→SC", _r03),
    ("R-04", "WF→US 연결·화면 흐름", _r04),
    ("R-05", "API→FR, 필드→ERD", _r05),
    ("R-06", "ENT 사용, M:N 금지", _r06),
    ("R-07", "BR 구현 방식", _r07),
    ("R-08", "실행계획 완료 조건·관련 ID·선행 관계", _r08),
    ("R-09", "기술 스택 일치", _r09),
)


def _order(v: Violation) -> tuple[str, str, int, int, str, str, str]:
    line = v.line
    rank = 0 if isinstance(line, int) else 1 if isinstance(line, str) else 2
    number = line if isinstance(line, int) else 0
    return (
        v.rule,
        v.file,
        rank,
        number,
        line if isinstance(line, str) else "",
        v.ref or "",
        v.message,
    )


def run_rules(pkg: PackageView) -> tuple[list[Violation], list[str]]:
    """등록표의 규칙을 모두 돌려 (규칙·파일·줄 순 위반, 위반 없는 규칙 ID) 를 돌려준다."""
    violations = sorted((v for _, _, rule in RULES for v in rule(pkg)), key=_order)
    failed = {v.rule for v in violations}
    return violations, [rule_id for rule_id, _, _ in RULES if rule_id not in failed]
