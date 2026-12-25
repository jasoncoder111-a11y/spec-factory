"""ERD·스웨거·업무 규칙 표를 정형 코드의 설계도(Entity)로 바꾼다. 모르면 추측하지 않고 거절한다."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

DERIVED = "파생 값"
_ENTITY_RE = re.compile(r"^### [\d.]+ \*\*(ENT-\d+)\*\* (.+?) \(`(\w+)`\)", re.MULTILINE)
_BR_RE = re.compile(r"BR-\d+")
_CHECK_RE = re.compile(r"CHECK `(\w+) >= (\w+)` \(`(\w+)`\)")
_ORDER_RE = re.compile(r"^목록은 .+$", re.MULTILINE)
_SHEET_RE = re.compile(
    r"한 번에 적기: (.+?) 하나에서 (.+?)[을를] 모두 펼쳐 적는다\."
    r"(?: (.+?)[이가] 예인 것만 펼친다\.)?"
)
_COLUMN_COUNT = 8
_PAGING = {"page", "page_size"}
_RANGE = {"_from": "__gte", "_to": "__lte"}


class UnsupportedSpec(Exception):
    """명세만으로 코드를 정할 수 없다. 사람이 명세를 고치거나 직접 만든다."""


@dataclass(frozen=True)
class Column:
    """ERD 엔티티 표의 한 행. name 은 Django 필드 이름이다(외래 키는 _id 를 뺀다)."""

    label: str
    column: str
    name: str
    type: str
    nullable: bool
    default: str
    unique: bool
    pattern: str
    target: str
    br: str
    length: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    check: tuple[str, str, str] | None = None
    note: str = ""


@dataclass(frozen=True)
class Derived:
    """저장하지 않는 응답 값."""

    name: str
    text: str


@dataclass(frozen=True)
class Rule:
    """업무 규칙 하나. 파생이면 막는 규칙이 아니라 계산하는 값이다."""

    br: str
    text: str
    message: str = ""
    derived: bool = False


@dataclass(frozen=True)
class Listing:
    """목록 API: 조건 이름 → ORM 조건, 검색 열, 규칙이 정하는 조건(이름 → 기본값)."""

    api: str = ""
    lookups: tuple[tuple[str, str], ...] = ()
    search: tuple[str, ...] = ()
    conditions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SheetLine:
    """한 화면에 여러 행 적기. 셋 다 ERD 의 논리명이고 only 는 없을 수 있다."""

    parent: str
    item: str
    only: str = ""


@dataclass(frozen=True)
class Entity:
    """정형 코드를 찍을 자료 하나."""

    name: str
    plural: str
    model: str
    table: str
    label: str
    columns: tuple[Column, ...]
    models: Mapping[str, str]
    create_api: str
    create: tuple[tuple[str, bool], ...]
    update_api: str
    listing: Listing
    derived: tuple[Derived, ...]
    related: tuple[str, ...]
    rules: tuple[Rule, ...]
    ent: str
    refs: str
    schema: str
    order: str
    sheet: SheetLine | None = None

    @property
    def key(self) -> Column | None:
        """사람이 읽는 유일한 키."""
        return next((c for c in self.columns if c.unique), None)

    @property
    def search(self) -> tuple[str, ...]:
        return self.listing.search

    def field(self, name: str) -> Column:
        """필드 이름으로 열을 찾는다."""
        for column in self.columns:
            if column.name == name:
                return column
        raise UnsupportedSpec(f"{self.table}: ERD에 없는 입력 {name}")


def model_classes(source: str) -> dict[str, str]:
    """models.py 원문에서 테이블 이름 → 모델 클래스 이름."""
    return {
        str(value.value): node.name
        for node in ast.parse(source).body
        if isinstance(node, ast.ClassDef)
        for value in _table_names(node)
    }


def _table_names(model: ast.ClassDef) -> list[ast.Constant]:
    meta = [n for n in model.body if isinstance(n, ast.ClassDef) and n.name == "Meta"]
    return [
        item.value
        for m in meta
        for item in m.body
        if isinstance(item, ast.Assign)
        and isinstance(item.targets[0], ast.Name)
        and item.targets[0].id == "db_table"
        and isinstance(item.value, ast.Constant)
    ]


def _column(cells: list[str]) -> Column:
    label, column, kind, length, null, default, constraint, note = cells
    pattern = re.search(r"형식 `([^`]+)`", constraint)
    target = re.search(r"FK → `(\w+)\.\w+`", constraint)
    br = _BR_RE.search(note)
    check = _CHECK_RE.search(constraint)
    column = column.strip("`")
    return Column(
        label=label,
        column=column,
        name=column.removesuffix("_id") if target else column,
        type=kind,
        nullable=null == "Y",
        default=default.strip("`"),
        unique=re.match(r"UNIQUE\b", constraint) is not None,
        pattern=pattern[1] if pattern else "",
        target=target[1] if target else "",
        br=br[0] if br else "",
        length=length,
        choices=_choices(column, constraint, note),
        check=(check[1], check[2], check[3]) if check else None,
        note=re.sub(r"\s*\((?:BR-\d+[·, ]*)+\)", "", note).strip(),
    )


def _choices(column: str, constraint: str, note: str) -> tuple[tuple[str, str], ...]:
    """선택지 `a`·`b` 와 설명의 표시 이름을 짝짓는다."""
    if "선택지" not in constraint:
        return ()
    values = re.findall(r"`(\w+)`", constraint.split("선택지", 1)[1])
    labels = [label.strip() for label in re.sub(r"\(.*?\)", "", note).split("·")]
    if len(values) != len(labels):
        raise UnsupportedSpec(f"{column}: 선택지 {len(values)}개와 표시 이름이 짝이 맞지 않음")
    return tuple(zip(values, labels, strict=True))


def _columns(table: str, section: str) -> tuple[Column, ...]:
    # 정규식 안의 | 는 표를 깨므로 칸 수가 다르면 거절한다.
    rows = [line for line in section.splitlines() if line.startswith("|")][2:]
    columns = []
    for row in rows:
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        if len(cells) != _COLUMN_COUNT:
            raise UnsupportedSpec(f"{table}: 열 표의 칸 수가 {_COLUMN_COUNT}개가 아님: {row}")
        columns.append(_column(cells))
    if sum(c.unique for c in columns) > 1:
        raise UnsupportedSpec(f"{table}: 유일한 열이 둘 이상이면 중복 문구를 정할 수 없음")
    return tuple(columns)


def _rules(text: str) -> dict[str, Rule]:
    """업무 규칙 표. 문구 열은 없어도 된다."""
    found: dict[str, Rule] = {}
    header: list[str] = []
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("| BR |"):
            header = cells
        match = re.fullmatch(r"\*\*(BR-\d+)\*\*", cells[0])
        if match and len(cells) > 2:
            position = header.index("문구") if "문구" in header else -1
            message = cells[position] if 0 <= position < len(cells) else ""
            found[match[1]] = Rule(
                match[1], cells[2], "" if message == "-" else message, "파생" in cells[1]
            )
    return found


def _sections(erd: str) -> dict[str, tuple[str, str, str]]:
    """테이블 → (ENT ID, 논리명, 엔티티 절 본문)."""
    found = {}
    for match in _ENTITY_RE.finditer(erd):
        rest = erd[match.end() :]
        end = re.search(r"^##", rest, re.MULTILINE)
        found[match[3]] = (match[1], match[2], rest[: end.start()] if end else rest)
    return found


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _operations(swagger: dict[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    """입력 스키마 이름 → (경로, 작업)."""
    found = {}
    for path, methods in swagger["paths"].items():
        for method in ("post", "patch"):
            operation = methods.get(method, {})
            content = operation.get("requestBody", {}).get("content", {})
            ref = content.get("application/json", {}).get("schema", {}).get("$ref", "")
            if ref:
                found[ref.rsplit("/", 1)[-1]] = (path, operation)
    return found


def _search_columns(table: str, columns: tuple[Column, ...], text: str) -> tuple[str, ...]:
    """'번호·이름 검색' 을 열 이름으로 바꾼다. 설명이 없으면 키만 찾는다."""
    words = [w.strip() for w in text.removesuffix("검색").split("·") if w.strip()]
    if not words:
        return tuple(c.name for c in columns if c.unique)
    names = []
    for word in words:
        hits = [c.name for c in columns if c.label.endswith(word)]
        if len(hits) != 1:
            raise UnsupportedSpec(f"{table}: 검색어 '{word}' 에 맞는 열이 {len(hits)}개")
        names.append(hits[0])
    return tuple(names)


def _lookup(table: str, columns: tuple[Column, ...], derived: set[str], param: str) -> str:
    fields = {c.name for c in columns}
    if param in fields or param in derived:
        return param
    for suffix, lookup in _RANGE.items():
        if param.endswith(suffix) and param.removesuffix(suffix) in fields:
            return param.removesuffix(suffix) + lookup
    raise UnsupportedSpec(f"{table}: 목록 조건 {param} 에 맞는 열이 없음")


def _listing(
    table: str, columns: tuple[Column, ...], derived: set[str], operation: dict[str, Any]
) -> Listing:
    lookups, conditions = [], []
    search: tuple[str, ...] = ()
    for param in operation.get("parameters", []):
        name, schema = param.get("name", ""), param.get("schema", {})
        if name in _PAGING:
            continue
        if name == "q":
            search = _search_columns(table, columns, param.get("description") or "")
        elif name in derived and "enum" in schema:
            conditions.append((name, str(schema.get("default", ""))))
        else:
            lookups.append((name, _lookup(table, columns, derived, name)))
    api = operation.get("operationId", "")
    return Listing(api, tuple(lookups), search, tuple(conditions))


def _derived(
    columns: tuple[Column, ...], properties: dict[str, Any]
) -> tuple[tuple[Derived, ...], tuple[str, ...]]:
    """파생 값을 규칙이 계산할 것과 외래 키를 따라 읽기만 하면 되는 것으로 나눈다."""
    targets = {c.target: c.name for c in columns if c.target}
    computed, related = [], []
    for name, schema in properties.items():
        text = schema.get("description") or ""
        if not text.startswith(DERIVED):
            continue
        source = re.fullmatch(rf"{DERIVED}: (\w+)\.\w+", text)
        if source and source[1] in targets:
            related.append(targets[source[1]])
        else:
            computed.append(Derived(name, text.removeprefix(DERIVED).lstrip(": ")))
    return tuple(computed), tuple(dict.fromkeys(related))


def schema_models(erd: str, swagger_text: str) -> dict[str, str]:
    """아직 모델이 없는 새 앱: 테이블 이름 → 스웨거 스키마 이름. 등록 API가 없으면 거절한다."""
    swagger = json.loads(swagger_text)
    operations = _operations(swagger)
    found = {table: _schema_of(table, swagger) for table in _sections(erd)}
    for table, schema in found.items():
        if f"{schema}Create" not in operations:
            raise UnsupportedSpec(f"{table}: 등록 API가 없어 코드를 찍을 수 없음")
    return found


def _schema_of(table: str, swagger: dict[str, Any]) -> str:
    schemas = swagger["components"]["schemas"]
    named = (name for name, s in schemas.items() if f"({table})" in s.get("description", ""))
    return next(named, "")


def read_entities(
    erd: str, swagger_text: str, rules_text: str, models: Mapping[str, str]
) -> tuple[Entity, ...]:
    """등록 API가 있는 자료를 ERD 순서대로 돌려준다."""
    swagger = json.loads(swagger_text)
    operations = _operations(swagger)
    rules = _rules(rules_text)
    entities = []
    for table, (ent, label, section) in _sections(erd).items():
        if f"{_schema_of(table, swagger)}Create" not in operations:
            continue
        if table not in models:
            raise UnsupportedSpec(f"{table}: models.py 에 모델이 없음")
        entities.append(_entity(table, (ent, label, section), swagger, (rules, models)))
    return tuple(entities)


def _entity(
    table: str,
    source: tuple[str, str, str],
    swagger: dict[str, Any],
    known: tuple[dict[str, Rule], Mapping[str, str]],
) -> Entity:
    ent, label, section = source
    rules, models = known
    schemas, operations = swagger["components"]["schemas"], _operations(swagger)
    schema = _schema_of(table, swagger)
    columns = _columns(table, section)
    path, create = operations[f"{schema}Create"]
    derived, related = _derived(columns, schemas[schema]["properties"])
    listing = _listing(
        table, columns, {d.name for d in derived}, swagger["paths"][path].get("get", {})
    )
    create_schema = schemas[f"{schema}Create"]
    required = set(create_schema.get("required", []))
    own = {c.br for c in columns if c.unique}
    refs = section.split("|", 1)[0]
    asked = {name for name, _ in listing.conditions}
    order = _ORDER_RE.search(section)
    return Entity(
        name=_snake(schema),
        plural=path.rsplit("/", 1)[-1].replace("-", "_"),
        model=models[table],
        table=table,
        label=label,
        columns=columns,
        models=models,
        create_api=create.get("operationId", ""),
        create=tuple((n, n in required) for n in create_schema["properties"]),
        update_api=operations.get(f"{schema}Update", ("", {}))[1].get("operationId", ""),
        listing=listing,
        derived=tuple(_explained(d, rules) for d in derived if d.name not in asked),
        related=related,
        rules=tuple(
            rules.get(br, Rule(br, ""))
            for br in dict.fromkeys(_BR_RE.findall(refs))
            if br not in own and not rules.get(br, Rule(br, "")).derived
        ),
        ent=ent,
        refs=refs.strip(),
        schema=schema,
        order=order[0] if order else "",
        sheet=_sheet_line(table, section),
    )


def _sheet_line(table: str, section: str) -> SheetLine | None:
    """'한 번에 적기: ...' 줄. 모양이 다르면 추측하지 않는다."""
    line = next((x for x in section.splitlines() if x.startswith("한 번에 적기")), "")
    if not line:
        return None
    match = _SHEET_RE.fullmatch(line.strip())
    if match is None:
        raise UnsupportedSpec(
            f"{table}: '한 번에 적기: <자료> 하나에서 <자료>을 모두 펼쳐 적는다.' 가 아님: {line}"
        )
    return SheetLine(match[1], match[2], match[3] or "")


def _explained(derived: Derived, rules: Mapping[str, Rule]) -> Derived:
    """파생 값 설명이 가리키는 파생 규칙의 본문을 덧붙인다."""
    texts = [rules[br].text for br in _BR_RE.findall(derived.text) if br in rules]
    return Derived(derived.name, ". ".join([derived.text, *texts]))
