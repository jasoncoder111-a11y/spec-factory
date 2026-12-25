"""ERD·스웨거에서 업무 앱의 화면 정의 screens.py 를 찍는다. 동작은 core/screens.py 가 맡는다."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from sf.production.blueprint import DERIVED, Column, Entity, SheetLine, UnsupportedSpec
from sf.production.excel_files import Form

_NOTICE = "공장이 명세에서 찍은 코드다. 고칠 일은 명세에서 고친다."
_KINDS = {"varchar": "text", "text": "long", "date": "date", "time": "time"}
_KINDS |= {"bool": "yes_no", "integer": "number"}
_SCHEMA_KINDS = {"boolean": "yes_no", "integer": "number"}
_ENDS = {"_from": "부터", "_to": "까지"}
_RESERVED = {"imports", "system", "static", "api"}
_PAGING = {"page", "page_size"}
Schema = Mapping[str, Any]


def screen_path(entity: Entity) -> str:
    """화면 주소. API 의 자원 이름과 같다."""
    return entity.plural.replace("_", "-")


def _kind(column: Column) -> str:
    if column.target:
        return "reference"
    if column.unique and column.type == "varchar":
        return "code"
    return "choice" if column.choices else _KINDS[column.type]


def _label(text: str) -> str:
    """'파생 값: 삭제 표시 안 된 점검 수 (BR-05)' → '점검 수'. 삭제된 행은 화면에 없다."""
    text = re.sub(r"\s*\([^)]*\)", "", text.removeprefix(DERIVED).lstrip(": "))
    return text.removeprefix("삭제 표시 안 된 ").strip()


def _hint(column: Column) -> str:
    """ERD 설명 가운데 입력하는 사람에게 쓸모 있는 것."""
    if column.choices:
        return ""
    note = re.sub(r"\s*\((?:BR-\d+[,·\s]*)+\)|BR-\d+", "", column.note).strip(" -")
    return note.replace("거짓이면", "아니오이면").replace("참이면", "예이면")


def _item(name: str, label: str, kind: str, **more: object) -> str:
    options = "".join(f", {key}={value!r}" for key, value in more.items() if value)
    return f"Item({name!r}, {label!r}, {kind!r}{options})"


def _column_item(column: Column, by_table: Mapping[str, Entity], form: bool = True) -> str:
    more: dict[str, object] = {"choices": column.choices}
    if column.target:
        more["target"] = screen_path(by_table[column.target])
    if form:
        blank = column.default == "빈 문자열"
        more |= {"hint": _hint(column), "optional": column.nullable or blank}
        more["initial"] = "" if blank or column.default in ("-", "NULL") else column.default
    return _item(column.name, column.label, _kind(column), **more)


def _title(entity: Entity, by_table: Mapping[str, Entity], seen: frozenset[str]) -> list[str]:
    """다른 화면에서 이 행을 알아볼 값. 키가 있으면 키와 이름, 없으면 외래 키·날짜·시각·선택지."""
    if entity.key:
        named = [c.name for c in entity.columns if c.type == "varchar" and _plain(c)]
        return [entity.key.name, *named[:1]]
    routes = []
    for column in entity.columns:
        if column.target and column.target not in seen:
            inner = _title(by_table[column.target], by_table, seen | {column.target})
            routes += [f"{column.name}__{route}" for route in inner]
    for kind in ("date", "time", "choice", "text"):
        routes += [c.name for c in entity.columns if _kind(c) == kind][:1]
    return routes


def _plain(column: Column) -> bool:
    return not (column.unique or column.choices or column.target)


def _schema_item(name: str, label: str, schema: Schema) -> str:
    """ERD 에 없는 값(파생 값과 그 조건)의 모양은 스웨거가 정한다."""
    choices = tuple((value, value) for value in schema.get("enum", []))
    if choices:
        return _item(name, label, "choice", choices=choices)
    shape = schema.get("format")
    kind = shape if shape in ("date", "time") else "text"
    return _item(name, label, _SCHEMA_KINDS.get(schema.get("type", ""), kind))


def _derived(entity: Entity, swagger: Schema) -> list[str]:
    properties = swagger["components"]["schemas"][entity.schema]["properties"]
    return [
        _schema_item(d.name, _label(properties[d.name]["description"]), properties[d.name])
        for d in entity.derived
    ]


def _filters(entity: Entity, by_table: Mapping[str, Entity], swagger: Schema) -> list[str]:
    columns = {c.name: c for c in entity.columns}
    properties = swagger["components"]["schemas"][entity.schema]["properties"]
    listing = swagger["paths"][f"/api/v1/{screen_path(entity)}"]["get"]
    items = []
    for param in listing.get("parameters", []):
        name, schema = param["name"], param["schema"]
        if name in _PAGING:
            continue
        ending = next((e for e in _ENDS if name.endswith(e)), "")
        base = columns.get(name.removesuffix(ending))
        if name in columns:
            items.append(_column_item(columns[name], by_table, form=False))
        elif ending and base:
            items.append(_item(name, f"{base.label}{_ENDS[ending]}", _kind(base)))
        else:
            text = param.get("description") or ""
            text = text or properties.get(name, {}).get("description") or name
            items.append(_schema_item(name, _label(text), schema))
    return items


def _screen(
    entity: Entity, by_table: Mapping[str, Entity], swagger: Schema, form: Form | None
) -> str:
    def listed(items: Sequence[str]) -> str:
        return "(" + "".join(f"{item}, " for item in items) + ")"

    one, name = entity.name, entity.schema
    title = _title(entity, by_table, frozenset({entity.table}))
    lines = [
        f'path="{screen_path(entity)}"',
        f'label="{entity.label}"',
        f"model={entity.model}",
        f"title={listed([repr(route) for route in title])}",
        f"items={listed([_column_item(c, by_table) for c in entity.columns])}",
        f"derived={listed(_derived(entity, swagger))}",
        f"filters={listed(_filters(entity, by_table, swagger))}",
        f"rows=list_{entity.plural}",
        f"query={name}QuerySerializer",
        f"create_input={name}CreateSerializer",
        f"create=create_{one}",
    ]
    if entity.update_api:
        lines += [f"update_input={name}UpdateSerializer", f"update=update_{one}"]
    if form:
        lines.append("exports=True")
    if form and form.imports:
        lines.append("imports=True")
    return f"Screen({', '.join(lines)})"


def _sheet(entity: Entity, line: SheetLine, by_table: Mapping[str, Entity]) -> str:
    """한 화면에 여러 행 적기. 명세의 이름을 열로 바꾸고, 정할 수 없으면 거절한다."""

    def refuse(reason: str) -> UnsupportedSpec:
        return UnsupportedSpec(f"{entity.table}: 한 번에 적기 - {reason}")

    def link(label: str) -> Column:
        found = [c for c in entity.columns if c.target and by_table[c.target].label == label]
        if len(found) != 1:
            raise refuse(f"{label} 을 가리키는 열이 {len(found)}개")
        return found[0]

    if not entity.update_api:
        raise refuse("수정 API가 없음")
    parent, item = link(line.parent), link(line.item)
    other = [c.label for c in entity.columns if c.target and c not in (parent, item)]
    if other or parent == item:
        raise refuse(f"줄마다 고를 외래 키는 둘 수 없음 {', '.join(other)}")
    ours, theirs = by_table[parent.target].columns, by_table[item.target].columns
    shared = [(a.name, b.name) for a in ours for b in theirs if a.target and a.target == b.target]
    if len(shared) != 1:
        raise refuse(f"{line.parent}·{line.item} 이 함께 가리키는 자료가 {len(shared)}개")
    made = f'path="{screen_path(entity)}", parent="{parent.name}", item="{item.name}"'
    made += f', shared=("{shared[0][0]}", "{shared[0][1]}")'
    if line.only:
        flag = next((c for c in theirs if c.label == line.only and c.type == "bool"), None)
        if flag is None:
            raise refuse(f"{line.item} 에 예·아니오 열 {line.only} 이 없음")
        made += f', only="{flag.name}"'
    return f"Sheet({made})"


def render_screens(
    app: str, entities: Sequence[Entity], swagger: Schema, forms: Sequence[Form]
) -> str:
    """화면 정의와 주소. 첫 자료의 목록이 첫 화면이다."""
    by_table = {e.table: e for e in entities}
    for entity in entities:
        missing = {c.target for c in entity.columns if c.target} - set(by_table)
        if screen_path(entity) in _RESERVED:
            raise UnsupportedSpec(f"{entity.table}: 공통 화면과 주소가 겹침 {screen_path(entity)}")
        if missing:
            raise UnsupportedSpec(f"{entity.table}: 화면이 없는 자료를 가리킴 {sorted(missing)}")
    by_entity = {f.entity.table: f for f in forms}
    screens = "".join(
        f"    {_screen(e, by_table, swagger, by_entity.get(e.table))},\n" for e in entities
    )
    sheets = "".join(f"    {_sheet(e, e.sheet, by_table)},\n" for e in entities if e.sheet)
    body = f"SCREENS = (\n{screens})\n\n"
    if sheets:
        body += f"SHEETS = (\n{sheets})\n\nurlpatterns = SheetSet(SCREENS, SHEETS).urls()\n"
    else:
        body += "urlpatterns = ScreenSet(SCREENS).urls()\n"
    sources = {
        "crud": r"\b(?:create|update)_\w+(?=[,)])",
        "models": r"(?<=model=)\w+",
        "queries": r"(?<=rows=)\w+",
        "serializers": r"\b\w+(?:Create|Update|Query)Serializer\b",
    }
    if sheets:
        imports = ["from apps.core.screens import Item, Screen"]
        imports.append("from apps.core.sheets import Sheet, SheetSet")
    else:
        imports = ["from apps.core.screens import Item, Screen, ScreenSet"]
    imports += [
        f"from apps.{app}.{module} import {', '.join(sorted(set(re.findall(pattern, body))))}"
        for module, pattern in sources.items()
    ]
    head = f'"""화면 정의: 자료마다 목록·등록·수정.\n\n{_NOTICE}\n"""\n\n'
    return head + "\n".join(imports) + "\n\n" + body
