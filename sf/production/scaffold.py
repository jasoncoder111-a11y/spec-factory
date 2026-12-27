"""설계도(Entity)로 정형 코드를 찍는다. AI를 쓰지 않으며 같은 명세에서는 늘 같은 코드가 나온다.

crud.py·queries.py·fixed_rules.py 는 완성된 코드다.
rules.py 는 로컬 모델이나 사람이 채울 작은 빈칸이다.
결과는 ruff 로 정렬·형식을 맞춘 뒤 쓴다.
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Sequence

from sf.production.blueprint import Column, Derived, Entity, UnsupportedSpec
from sf.production.fixed_rules import (
    check_name,
    fixed_blocks,
    has_fixed_rows,
    is_fixed_rule,
    unknown_values,
)

MAX_ARGS = 5
_NOTICE = "공장이 ERD·스웨거에서 찍은 코드다. 고칠 일은 명세나 rules.py 에서 고친다."
_CLASSES = {
    "0-9": ("숫자", "0"),
    "A-Z": ("영문 대문자", "A"),
    "a-z": ("영문 소문자", "a"),
    "A-Z0-9": ("영문 대문자·숫자", "A"),
    "A-Za-z": ("영문", "A"),
}
_TOKEN_RE = re.compile(r"\[([^\]]+)\](?:\{(\d+)(?:,(\d+))?\})?|([\w-])")
_PY_TYPES = {"varchar": "str", "text": "str", "date": "date", "time": "time"}
_PY_TYPES |= {"bool": "bool", "integer": "int"}
_WRAP = 44


def _particle(word: str, with_final: str, without: str) -> str:
    """받침에 맞는 조사를 붙인다."""
    code = ord(word[-1]) - ord("가")
    return word + (with_final if 0 <= code < 11172 and code % 28 else without)


def pattern_tokens(pattern: str) -> list[tuple[str, str, str, str]] | None:
    body = pattern.removeprefix("^").removesuffix("$")
    tokens = [m.groups(default="") for m in _TOKEN_RE.finditer(body)]
    whole = "".join(m[0] for m in _TOKEN_RE.finditer(body)) == body
    known = all(literal or name in _CLASSES for name, _, _, literal in tokens)
    return [(a, b, c, d) for a, b, c, d in tokens] if whole and known else None


def format_message(label: str, pattern: str) -> str:
    """형식 정규식을 사람이 읽는 문구로 바꾼다."""
    tokens = pattern_tokens(pattern)
    if not tokens:
        return f"{label}의 형식이 올바르지 않습니다."
    if len(tokens) == 1 and not tokens[0][3]:
        name, low, high, _ = tokens[0]
        count = f"{low}~{high}자" if high else f"{low or 1}자리"
        return f"{_particle(label, '은', '는')} {_CLASSES[name][0]} {count}여야 합니다."
    sample = "".join(lit or _CLASSES[name][1] * int(low or 1) for name, low, _, lit in tokens)
    return f"{_particle(label, '은', '는')} {sample} 형식이어야 합니다."


def _python_type(entity: Entity, column: Column) -> str:
    if column.target:
        name = entity.models[column.target]
    elif column.type in _PY_TYPES:
        name = _PY_TYPES[column.type]
    else:
        raise UnsupportedSpec(f"{entity.table}.{column.column}: 모르는 타입 {column.type}")
    return f"{name} | None" if column.nullable else name


def _default(column: Column) -> str | None:
    """생략했을 때의 값. '오늘' 처럼 계산이 필요하면 None 을 돌려준다."""
    if column.nullable:
        return "None"
    if column.choices:
        return f'"{column.default}"'
    return {"빈 문자열": '""', "true": "True", "false": "False"}.get(column.default)


def _can_create(entity: Entity) -> bool:
    return all(req or _default(entity.field(name)) is not None for name, req in entity.create)


def _check_calls(entity: Entity, entities: Sequence[Entity], values: str) -> list[str]:
    """규칙을 명세 순서대로 부른다. 찍은 규칙과 빈칸은 파일만 다르다."""
    calls = []
    for rule in entity.rules:
        module = "fixed_rules" if is_fixed_rule(rule, entity, entities) else "rules"
        calls.append(f"{module}.{check_name(entity, rule)}({entity.name}, {values})")
    return calls


_DELETED_NOTE = "모든 모델에 is_deleted 가 있다. 참이면 삭제 표시된 행이다."


_DAYS_NOTE = (
    "날짜 열에 날 수 열을 더할 때는 add_days(날짜 식, 날 수 식) 을 쓴다. "
    "식은 <, > 로 비교할 수 없다. annotate 로 이름을 붙인 뒤 이름__lt=값 처럼 비교한다."
)

_MINUTES_NOTE = (
    "두 시각 사이의 분은 minutes_between(시작 시각 식, 끝 시각 식) 으로 얻는다. 정수 식이다. "
    "시각 열끼리 바로 빼지 않는다."
)


_TIME_TOOLS = ("from datetime import time", "from apps.core.dates import minutes_between")


def has_times(entities: Sequence[Entity]) -> bool:
    """시각 열이 하나라도 있는가. 없으면 시각 이야기를 찍지 않는다."""
    return any(column.type == "time" for entity in entities for column in entity.columns)


def _calc_notes(entities: Sequence[Entity]) -> list[str]:
    return [_DAYS_NOTE, *([_MINUTES_NOTE] if has_times(entities) else [])]


def _docstring(lines: Sequence[str], indent: str = "    ") -> str:
    wrapped = [part for line in lines for part in (textwrap.wrap(line, _WRAP) or [""])]
    while not wrapped[-1]:
        wrapped.pop()
    if len(wrapped) == 1:
        return f'{indent}"""{wrapped[0]}"""'
    body = "\n".join(f"{indent}{part}".rstrip() for part in wrapped).lstrip()
    return f'{indent}"""{body}\n{indent}"""'


def _validator(column: Column) -> str:
    message = format_message(column.label, column.pattern)
    name = f"_{column.name.upper()}_RE"
    body = column.pattern.removeprefix("^").removesuffix("$")
    return f'''{name} = re.compile(r"{body}")


def validate_{column.name}({column.name}: str) -> None:
    """{column.br}: {column.label} 형식."""
    if not {name}.fullmatch({column.name}):
        raise BusinessRuleViolation("{message}", br_id="{column.br}")
'''


def _violation(entity: Entity) -> str:
    key = entity.key
    if key is None:
        return '"저장할 수 없는 값입니다.", "DB"'
    return f'"{_particle(key.label, "이", "가")} 중복됩니다.", "{key.br}"'


def _create(entity: Entity, entities: Sequence[Entity]) -> str:
    given = sorted(entity.create, key=lambda item: not item[1])
    direct, overflow = given[:MAX_ARGS], given[MAX_ARGS:]
    params = []
    for name, required in direct:
        column = entity.field(name)
        default = "" if required else f" = {_default(column)}"
        params.append(f"{name}: {_python_type(entity, column)}{default}")
    extra = [(entity.field(n), req) for n, req in overflow]
    names = {name for name, _ in entity.create}
    extra += [(c, False) for c in entity.columns if c.name not in names]
    fields = [
        f"    {c.name}: "
        + (f"Required[{_python_type(entity, c)}]" if req else _python_type(entity, c))
        for c, req in extra
    ]
    typed = f"Imported{entity.model}"
    values = ", ".join(f'"{name}": {name}' for name, _ in direct)
    key = entity.key
    steps = [f"values: dict[str, Any] = {{{values}, **imported}}"]
    if key and key.pattern:
        steps.append(f'validate_{key.name}(values["{key.name}"])')
    steps.append(f"{entity.name} = {entity.model}(**values)")
    steps += _check_calls(entity, entities, "values")
    steps += [f"save_record({entity.name}, {_violation(entity)})", f"return {entity.name}"]
    body = "\n".join(f"    {step}" for step in steps)
    doc = _docstring([f"{entity.create_api}: {_particle(entity.label, '을', '를')} 등록한다."])
    class_doc = _docstring([f"{entity.label}: 등록 화면에는 없고 엑셀 등이 넘기는 값."])
    return f"""class {typed}(ImportedCommon, total=False):
{class_doc}

{chr(10).join(fields)}


@transaction.atomic
def create_{entity.name}({", ".join(params)}, **imported: Unpack[{typed}]) -> {entity.model}:
{doc}
{body}
"""


def _update(entity: Entity, entities: Sequence[Entity]) -> str:
    key, name = entity.key, entity.name
    steps = []
    if key and key.pattern:
        steps += [f'if "{key.name}" in changes:', f'    validate_{key.name}(changes["{key.name}"])']
    steps += _check_calls(entity, entities, "changes")
    steps += [f"apply_changes({name}, changes, {_violation(entity)})", f"return {name}"]
    body = "\n".join(f"    {step}" for step in steps)
    doc = _docstring(
        [f"{entity.update_api}: {_particle(entity.label, '을', '를')} 수정·삭제 표시한다."]
    )
    return f"""@transaction.atomic
def update_{name}({name}: {entity.model}, **changes: Any) -> {entity.model}:
{doc}
{body}
"""


_SAVE = '''def save_record(record: BaseRecord, message: str, br_id: str) -> None:
    """저장한다. DB 제약조건 위반은 업무 규칙 위반으로 바꾼다."""
    try:
        with transaction.atomic():
            record.save()
    except IntegrityError:
        raise BusinessRuleViolation(message, br_id=br_id) from None


def apply_changes(record: BaseRecord, changes: dict[str, Any], message: str, br_id: str) -> None:
    """바뀐 값을 넣고 row_version 을 1 올려 저장한다."""
    for name, value in changes.items():
        setattr(record, name, value)
    record.row_version += 1
    save_record(record, message, br_id)


class ImportedCommon(TypedDict, total=False):
    """엑셀로 받은 새 행이 지키는 공통 열."""

    id: uuid.UUID
    updated_source: str
    is_deleted: bool
'''


def _module(title: str, imports: Sequence[tuple[str, str]], blocks: Sequence[str]) -> str:
    """쓰는 이름의 import 만 남겨 모듈을 만든다."""
    body = "\n\n".join(blocks)
    used = [
        line for name, line in imports if not name or re.search(rf"\b{re.escape(name)}\b", body)
    ]
    return f'"""{title}\n\n{_NOTICE}\n"""\n\n' + "\n".join(used) + f"\n\n{body}"


def _model_imports(app: str, entities: Sequence[Entity]) -> list[tuple[str, str]]:
    models = sorted({m for e in entities for m in e.models.values()})
    return [(m, f"from apps.{app}.models import {m}") for m in models]


def render_crud(app: str, entities: Sequence[Entity]) -> str:
    """형식 검사·저장·등록·수정 코드."""
    imports = [
        ("re", "import re"),
        ("uuid", "import uuid"),
        ("date", "from datetime import date"),
        *([("time", "from datetime import time")] if has_times(entities) else []),
        ("Any", "from typing import Any"),
        ("Required", "from typing import Required"),
        ("TypedDict", "from typing import TypedDict"),
        ("Unpack", "from typing import Unpack"),
        ("IntegrityError", "from django.db import IntegrityError"),
        ("transaction", "from django.db import transaction"),
        ("BaseRecord", "from apps.core.models import BaseRecord"),
        ("rules", f"from apps.{app} import rules"),
        ("fixed_rules", f"from apps.{app} import fixed_rules"),
        ("BusinessRuleViolation", f"from apps.{app}.domain import BusinessRuleViolation"),
        *_model_imports(app, entities),
    ]
    blocks = [_validator(e.key) for e in entities if e.key and e.key.pattern]
    blocks.append(_SAVE)
    for entity in entities:
        if _can_create(entity):
            blocks.append(_create(entity, entities))
        if entity.update_api:
            blocks.append(_update(entity, entities))
    return _module("등록·수정.", imports, blocks)


_QUERY_HELPERS = '''CHOICE_LIMIT = 20


def _filtered[T: BaseRecord](
    rows: QuerySet[T], filters: Mapping[str, Any], lookups: Mapping[str, str], search: Sequence[str]
) -> QuerySet[T]:
    """filters 에 있는 조건만 적용한다."""
    if filters.get("q") and search:
        rows = rows.filter(_matching(filters["q"], search))
    return rows.filter(**{lookups[name]: filters[name] for name in lookups if name in filters})


def _matching(text: str, fields: Sequence[str]) -> Q:
    match = Q()
    for field in fields:
        match |= Q(**{f"{field}__icontains": text})
    return match


def search_choices[T: BaseRecord](
    rows: QuerySet[T], query: str, kept: QuerySet[T], fields: Sequence[str]
) -> tuple[list[T], bool]:
    """입력 칸의 후보를 최대 CHOICE_LIMIT 개와 더 있는지. 고른 항목(kept)은 맨 앞에 남긴다."""
    if query.strip():
        rows = rows.filter(_matching(query.strip(), fields))
    found = list(rows[: CHOICE_LIMIT + 1])
    more = len(found) > CHOICE_LIMIT
    chosen = list(kept[:1])
    others = [row for row in found[:CHOICE_LIMIT] if row not in chosen]
    return chosen + others, more
'''


def _uses_today(entity: Entity, entities: Sequence[Entity]) -> bool:
    slots = _has_row_slot(entity, entities) or _value_slots(entity, entities)
    return bool(entity.listing.conditions or slots)


def _rows(entity: Entity, entities: Sequence[Entity], today: str) -> str:
    source = f"{entity.model}.objects.all()"
    if _has_row_slot(entity, entities):
        source = f"rules.{entity.name}_rows({today})"
    elif has_fixed_rows(entity, entities):
        source = f"fixed_rules.{entity.name}_rows()"
    for derived in _value_slots(entity, entities):
        source = f"rules.{entity.name}_{derived.name}({source}, {today})"
    related = ", ".join(f'"{name}"' for name in entity.related)
    return f"{source}.select_related({related})" if related else source


def _has_row_slot(entity: Entity, entities: Sequence[Entity]) -> bool:
    needed = bool(entity.derived) or entity.key is None
    return needed and not has_fixed_rows(entity, entities)


def _value_slots(entity: Entity, entities: Sequence[Entity]) -> list[Derived]:
    """나머지는 찍었고 값 하나씩만 남은 빈칸."""
    return unknown_values(entity, entities) if has_fixed_rows(entity, entities) else []


def _listing(entity: Entity, entities: Sequence[Entity]) -> str:
    today = ", today: date | None = None" if _uses_today(entity, entities) else ""
    lookups = ", ".join(f'"{a}": "{b}"' for a, b in entity.listing.lookups)
    search = ", ".join(f'"{name}"' for name in entity.listing.search)
    steps = ["day = today or timezone.localdate()"] if today else []
    steps += [f"rows = {_rows(entity, entities, 'day')}", "if not include_deleted:"]
    steps.append("    rows = rows.filter(is_deleted=False)")
    for name, default in entity.listing.conditions:
        value = f'filters.get("{name}", "{default}")'
        steps.append(f"rows = rows.filter(rules.{entity.name}_{name}_condition({value}, day))")
    result = f"_filtered(rows, filters, {{{lookups}}}, [{search}])"
    order = f'.order_by("{entity.key.name}")' if entity.key else ""
    steps.append(f"return {result}{order}")
    body = "\n".join(f"    {step}" for step in steps)
    doc = _docstring([f"{entity.listing.api}: {entity.label} 목록. 있는 조건만 적용한다."])
    return f"""def list_{entity.plural}(
    filters: Mapping[str, Any], *, include_deleted: bool = False{today}
) -> QuerySet[{entity.model}]:
{doc}
{body}
"""


def _single(entity: Entity, entities: Sequence[Entity]) -> str:
    rows = _rows(entity, entities, "timezone.localdate()")
    name, model = entity.name, entity.model
    return f'''def get_{name}({name}_id: uuid.UUID) -> {model}:
    """삭제 표시된 것도 돌려준다. 없으면 DoesNotExist."""
    return {rows}.get(pk={name}_id)


def find_{name}({name}_id: uuid.UUID) -> {model} | None:
    """삭제 표시되지 않은 것 하나. 없으면 None."""
    return {rows}.filter(pk={name}_id, is_deleted=False).first()
'''


def render_queries(app: str, entities: Sequence[Entity]) -> str:
    """목록·검색·한 건 조회 코드."""
    imports = [
        ("uuid", "import uuid"),
        ("Mapping", "from collections.abc import Mapping"),
        ("Sequence", "from collections.abc import Sequence"),
        ("date", "from datetime import date"),
        ("Any", "from typing import Any"),
        ("Q", "from django.db.models import Q"),
        ("QuerySet", "from django.db.models import QuerySet"),
        ("timezone", "from django.utils import timezone"),
        ("BaseRecord", "from apps.core.models import BaseRecord"),
        ("rules", f"from apps.{app} import rules"),
        ("fixed_rules", f"from apps.{app} import fixed_rules"),
        *_model_imports(app, entities),
    ]
    blocks = [_QUERY_HELPERS]
    for entity in entities:
        blocks += [_listing(entity, entities), _single(entity, entities)]
    return _module("목록·검색·조회.", imports, blocks)


def _reference_notes(entity: Entity, entities: Sequence[Entity]) -> list[str]:
    models = {other.table: other.model for other in entities}
    return [
        f"{c.name} 값은 번호가 아니라 {models[c.target]} 객체다. 다시 조회하지 않는다. "
        f"{models[c.target]} 의 열도 "
        f'changes.get("{c.name}", {entity.name}.{c.name}) 로 얻은 새 객체에서 읽는다.'
        for c in entity.columns
        if c.target in models
    ]


def _check_slots(entity: Entity, entities: Sequence[Entity]) -> list[str]:
    if not (_can_create(entity) or entity.update_api):
        return []
    slots = []
    for rule in entity.rules:
        if is_fixed_rule(rule, entity, entities):
            continue
        doc = _docstring(
            [
                f"{rule.br}: {rule.text}",
                "",
                f"{_particle(entity.label, '을', '를')} 등록·수정하기 직전에 부른다. "
                "이 자료에 해당하는 부분만 검사한다.",
                f"{entity.name} 은 바꾸기 전 값, changes 는 바꿀 값(필드 이름 → 값)이다.",
                f"등록이면 {entity.name}._state.adding 이 참이고 둘 다 새 값이다. 저장된 뒤의 값은",
                f'changes.get("필드", {entity.name}.필드) 로 얻는다.',
                *_reference_notes(entity, entities),
                "어기면 BusinessRuleViolation 을 낸다.",
                f'문구: "{rule.message}"' if rule.message else "",
                f'br_id: "{rule.br}"',
                "오늘 날짜는 timezone.localdate() 로 얻는다.",
                _DELETED_NOTE,
            ]
        )
        head = f"def {check_name(entity, rule)}({entity.name}: {entity.model}"
        slots.append(
            f"{head}, changes: dict[str, Any]) -> None:\n"
            f'{doc}\n    raise NotImplementedError("{rule.br}")\n'
        )
    return slots


def _row_slots(entity: Entity, entities: Sequence[Entity]) -> list[str]:
    slots = []
    if _has_row_slot(entity, entities):
        lines, notes = [f"{entity.label} 전체를 목록에 보일 순서대로 돌려준다."], [_DELETED_NOTE]
        if entity.derived:
            lines = [f"{entity.label} 전체에 파생 값을 annotate 로 붙인다."]
            notes += _calc_notes(entities)
        lines = [f"{lines[0]} 삭제 표시된 행도 남긴다.", ""]
        lines += [f"{d.name}: {d.text}" for d in entity.derived]
        if not entity.derived:
            lines += ["order_by 만 한다. 붙일 값이 없으니 annotate 는 쓰지 않는다.", entity.order]
        elif entity.key is None:
            lines += ["목록에 보일 순서대로 order_by 도 한다.", entity.order]
        doc = _docstring([*lines, *notes])
        slots.append(
            f"def {entity.name}_rows(today: date) -> QuerySet[{entity.model}]:\n"
            f'{doc}\n    raise NotImplementedError("{entity.name}_rows")\n'
        )
    for derived in _value_slots(entity, entities):
        name = f"{entity.name}_{derived.name}"
        lines = [f"{entity.label} 행들(rows)에 {derived.name} 을 annotate 로 붙여 돌려준다.", ""]
        lines += [f"{derived.name}: {derived.text}", "행을 빼거나 더하지 않는다."]
        doc = _docstring([*lines, _DELETED_NOTE, *_calc_notes(entities)])
        rows = f"QuerySet[{entity.model}]"
        slots.append(
            f"def {name}(rows: {rows}, today: date) -> {rows}:\n"
            f'{doc}\n    raise NotImplementedError("{name}")\n'
        )
    for name, _ in entity.listing.conditions:
        doc = _docstring(
            [f"{entity.listing.api}: 목록 조건 {name} 의 값을 Q 조건으로 바꾼다.", _DELETED_NOTE]
        )
        slots.append(
            f"def {entity.name}_{name}_condition(value: str, today: date) -> Q:\n"
            f'{doc}\n    raise NotImplementedError("{name}")\n'
        )
    return slots


def render_rules(app: str, entities: Sequence[Entity]) -> str:
    """채울 빈칸. 자료 하나 × 규칙 하나가 함수 하나다."""
    tools = ("Case", "Count", "Exists", "F", "OuterRef", "Q", "QuerySet", "Subquery", "Value")
    always = [
        "from datetime import date, timedelta",
        "from typing import Any",
        *(f"from django.db.models import {name}" for name in tools),
        "from django.db.models import BooleanField, IntegerField, When",
        "from django.utils import timezone",
        "from apps.core.dates import add_days",
        *(_TIME_TOOLS if has_times(entities) else ()),
        f"from apps.{app}.domain import BusinessRuleViolation",
        *(line for _, line in _model_imports(app, entities)),
    ]
    imports = [("", line) for line in always]
    blocks = [
        slot for e in entities for slot in (*_check_slots(e, entities), *_row_slots(e, entities))
    ]
    return _module("업무 규칙 빈칸.", imports, blocks).replace(_NOTICE, "이 파일만 채운다.")


def render_fixed_rules(app: str, entities: Sequence[Entity]) -> str:
    """늘 같은 모양의 규칙. 찍을 것이 없으면 빈 문자열."""
    blocks = fixed_blocks(entities)
    if not blocks:
        return ""
    imports = [
        ("Any", "from typing import Any"),
        *((n, f"from django.db.models import {n}") for n in ("Count", "IntegerField", "OuterRef")),
        *((n, f"from django.db.models import {n}") for n in ("QuerySet", "Subquery")),
        ("Coalesce", "from django.db.models.functions import Coalesce"),
        ("BusinessRuleViolation", f"from apps.{app}.domain import BusinessRuleViolation"),
        *_model_imports(app, entities),
    ]
    return _module("늘 같은 모양의 업무 규칙.", imports, blocks)
