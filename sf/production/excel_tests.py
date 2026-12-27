"""규칙의 뜻을 몰라도 쓸 수 있는 엑셀 시험을 찍는다 (T-35, PRD §7.2 검사 14).

- 내보낸 칸은 명세의 열 대응대로다. 열이 서로 바뀐 것은 다시 가져오면 상쇄되어 보이지 않는다.
- 같은 파일을 다시 가져오면 아무것도 바뀌지 않는다.
- 잘못 적은 칸은 그 행만 막고 열 이름을 말한다. 잘못된 값은 ERD 의 타입에서 정한다.
- 빈 PC 로 모두 옮기면 값이 같다. 규칙은 옮길 때도 막을 수 있으므로, 막은 까닭을 말하면 인정한다.

마지막은 어느 규칙이 막아야 하는지 가리지 않는다. 그것은 사람이 쓴 합격 시험의 몫이다.
"""

from __future__ import annotations

import re
import string
from collections.abc import Sequence

from sf.production.blueprint import Column, Entity
from sf.production.excel_files import Form, resource
from sf.production.scaffold import pattern_tokens

EXCEL_TESTS = "tests/excel/test_stamped_excel.py"
_ALPHABETS = {
    "0-9": string.digits,
    "A-Z": string.ascii_uppercase,
    "a-z": string.ascii_lowercase,
    "A-Z0-9": string.digits + string.ascii_uppercase,
    "A-Za-z": string.ascii_letters,
}
_WRONG = {"bool": "모르는 값", "integer": 1.5, "date": "내일", "time": "25:00"}

_HEAD = '''"""엑셀로 내보내고 가져와도 값이 그대로인지 본다. 공장이 명세의 양식 표에서 찍었다.

공장이 명세에서 찍은 코드다. 다시 찍으면 덮어쓰므로 사람이 쓰는 시험은 다른 파일에 둔다.
"""

import io
import random
from collections.abc import Callable
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import models
from django.test import Client
from django.utils import timezone
from openpyxl import load_workbook

from apps.core.domain import BusinessRuleViolation
from apps.core.models import ImportIssue
from apps.{app} import crud, serializers
from apps.{app}.models import {models}

pytestmark = pytest.mark.django_db(transaction=True)
Row = dict[str, Any]
COMMON = {{"id", "created_at", "updated_at", "updated_source", "row_version", "is_deleted"}}


class Form(NamedTuple):
    """가져올 수 있는 양식 하나."""

    name: str
    path: str
    model: Any
    create: Callable[..., Any]
    update: Callable[..., Any]
    serializer: Any


# 가리키는 자료가 먼저 온다.
FORMS: tuple[Form, ...] = (
{forms}
)
# 형식이 정해진 열: 자리마다 쓸 수 있는 글자
KEYS: dict[str, list[str]] = {keys}
# 양식마다 (열, 읽을 값, 값마다의 표시 이름)
COLUMNS: dict[str, list[tuple[str, str, dict[Any, str]]]] = {columns}
# 양식마다 (열, 잘못 적은 값)
WRONG: dict[str, list[tuple[str, Any]]] = {wrong}


@pytest.fixture(autouse=True)
def data_dir(settings: Any, tmp_path: Path) -> None:
    settings.DATA_DIR = tmp_path


class World:
    """지어낸 자료 한 벌. 같은 seed 는 늘 같은 자료를 만든다."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.made: dict[Any, list[Any]] = {{}}
        self.count = 0

    def _related(self, model: Any) -> Any:
        if model not in self.made:
            self.made[model] = []
            self.made[model] = [model.objects.create(**self.values(model)) for _ in range(2)]
        return self.rng.choice(self.made[model]) if self.made[model] else None

    def _text(self, field: Any) -> str:
        if field.name in KEYS:
            place, found = self.count, ""
            for letters in reversed(KEYS[field.name]):
                place, at = divmod(place, len(letters))
                found = letters[at] + found
            return found
        if field.unique:
            return str(self.count)
        shapes = ["가나다", "=1+1", "00123"]
        if field.max_length is None:
            shapes.append("첫 줄\\n둘째 줄")
        return self.rng.choice(shapes)[: field.max_length]

    def _value(self, field: Any) -> Any:
        if field.null and self.rng.random() < 0.25:
            return None
        if isinstance(field, models.ForeignKey):
            return self._related(field.related_model)
        if field.choices:
            return self.rng.choice([value for value, _ in field.choices])
        if isinstance(field, models.BooleanField):
            return self.rng.random() < 0.7
        if isinstance(field, models.DateField):
            return timezone.localdate() + timedelta(days=self.rng.randint(-2, 2))
        if isinstance(field, models.TimeField):
            return time(self.rng.randint(9, 11), self.rng.choice((0, 30)))
        if isinstance(field, models.IntegerField):
            return self._number(field)
        return "" if field.blank and self.rng.random() < 0.25 else self._text(field)

    def _number(self, field: Any) -> int:
        forms = [form for form in FORMS if form.model is field.model]
        limits = forms[0].serializer().fields[field.name] if forms else None
        low = getattr(limits, "min_value", None) or 0
        high = getattr(limits, "max_value", None)
        return self.rng.randint(low, low + 3 if high is None else min(low + 3, high))

    def values(self, model: Any) -> Row:
        self.count += 1
        fields = [f for f in model._meta.concrete_fields if f.name not in COMMON]
        return {{field.name: self._value(field) for field in fields}}


def export(form: Form) -> bytes:
    response = Client().get(f"/api/v1/{{form.path}}/export.xlsx")
    assert response.status_code == 200, response.content
    return response.content


def rows(data: bytes) -> dict[str, Row]:
    """id 마다 한 행. 고친 시각은 가져올 때 바뀌므로 뺀다."""
    lines = list(load_workbook(io.BytesIO(data)).worksheets[0].iter_rows(values_only=True))
    heads = [str(head) for head in lines[0]]
    found = [dict(zip(heads, line, strict=True)) for line in lines[1:]]
    for row in found:
        row.pop("updated_at")
    return {{str(row["id"]): row for row in found}}


def load(form: Form, data: bytes) -> list[ImportIssue]:
    """미리보기 뒤 반영한다. 막힌 행을 돌려준다."""
    ImportIssue.objects.all().delete()
    client = Client()
    sent = {{"file": SimpleUploadedFile("a.xlsx", data), "form": form.name}}
    preview = client.post("/api/v1/core/imports", sent)
    assert preview.status_code == 201, preview.content
    applied = client.post(
        f"/api/v1/core/imports/{{preview.json()['id']}}/apply",
        {{"resolutions": {{}}}},
        content_type="application/json",
    )
    assert applied.status_code == 200, applied.content
    return list(ImportIssue.objects.order_by("row_number"))


def shown(row: Any, source: str, labels: dict[Any, str]) -> Any:
    """명세대로면 엑셀 칸에 보일 값."""
    value = row
    for name in source.split("."):
        value = None if value is None else getattr(value, name)
    if labels:
        return labels[value]
    return None if value in (None, "") else str(value)


@pytest.mark.parametrize("form", FORMS, ids=lambda form: form.path)
def test_excel_cells_follow_the_spec(form: Form) -> None:
    """열마다 명세가 정한 값이 표시 이름과 읽을 수 있는 키로 적힌다."""
    world = World(3)
    for _ in range(8):
        form.model.objects.create(**world.values(form.model))
    found = rows(export(form))
    for row in form.model.objects.all():
        for header, source, labels in COLUMNS[form.name]:
            cell = found[str(row.pk)][header]
            plain = cell.date() if isinstance(cell, datetime) else cell
            text = None if plain is None else str(plain).removeprefix("'")
            assert text == shown(row, source, labels), header


@pytest.mark.parametrize("form", FORMS, ids=lambda form: form.path)
def test_excel_the_same_file_changes_nothing(form: Form) -> None:
    """내보낸 파일을 그대로 가져오면 막히는 행도 바뀌는 행도 없다."""
    world = World(1)
    for number in range(8):
        form.model.objects.create(**world.values(form.model), is_deleted=number % 4 == 0)
    data = export(form)
    assert len(rows(data)) >= 8
    assert [issue.message for issue in load(form, data)] == []
    assert rows(export(form)) == rows(data)


@pytest.mark.parametrize("form", FORMS, ids=lambda form: form.path)
def test_excel_a_wrong_cell_refuses_only_its_row(form: Form) -> None:
    """잘못 적은 칸마다 그 행만 막고, 어느 열인지 말한다."""
    world, cases = World(2), WRONG[form.name]
    for _ in range(len(cases) + 1):
        form.model.objects.create(**world.values(form.model))
    before = export(form)
    book = load_workbook(io.BytesIO(before))
    sheet = book.worksheets[0]
    heads = [cell.value for cell in sheet[1]]
    for number, (header, value) in enumerate(cases, start=2):
        sheet.cell(number, heads.index(header) + 1).value = value
    changed = io.BytesIO()
    book.save(changed)
    issues = load(form, changed.getvalue())
    assert [issue.row_number for issue in issues] == list(range(2, len(cases) + 2))
    for issue, (header, _) in zip(issues, cases, strict=True):
        assert header in issue.message
    assert rows(export(form)) == rows(before)
'''

_MOVE = '''

def filled(world: World) -> None:
    """화면과 같은 쓰기 함수로 등록한다. 규칙이 막는 자료는 버린다."""
    for form in FORMS:
        kept = world.made.setdefault(form.model, [])
        for _ in range(20):
            values = world.values(form.model)
            fields = form.model._meta.concrete_fields
            if any(values.get(f.name, "") is None and not f.null for f in fields):
                continue  # 가리킬 자료가 아직 없다
            try:
                kept.append(form.create(**values))
            except BusinessRuleViolation:
                continue
            if len(kept) == 3:
                break
    for form in reversed(FORMS):
        for row in world.made[form.model]:
            links = [link.get_accessor_name() for link in form.model._meta.related_objects]
            if world.rng.random() < 0.3 and not any(getattr(row, n).exists() for n in links):
                try:
                    form.update(form.model.objects.get(pk=row.pk), is_deleted=True)
                except BusinessRuleViolation:
                    continue


def test_excel_moving_to_an_empty_pc_keeps_every_value() -> None:
    """온 행은 값이 모두 같고, 오지 못한 행은 막은 규칙을 말한다."""
    moved = set()
    for seed in range(6):
        filled(World(seed))
        files = [(form, export(form)) for form in FORMS]
        for form in reversed(FORMS):
            form.model.objects.all().delete()
        lost = False
        for form, data in files:
            issues = load(form, data)
            sent, came = rows(data), rows(export(form))
            for issue in issues:
                known = issue.br_id or (lost and "없는 값입니다" in issue.message)
                assert known, f"{form.name}: {issue.message}"
            assert came == {key: row for key, row in sent.items() if key in came}
            assert len(sent) - len(came) == len(issues)
            lost = lost or bool(issues)
            moved |= {form.name} if came else set()
        for form in reversed(FORMS):
            form.model.objects.all().delete()
    if missing := [form.name for form in FORMS if form.name not in moved]:
        pytest.skip(f"규칙에 맞는 자료를 지어내지 못한 양식: {', '.join(missing)}")
'''


def alphabets(pattern: str) -> list[str] | None:
    """형식 정규식을 자리마다 쓸 수 있는 글자로 바꾼다. 모르는 형식이면 None."""
    tokens = pattern_tokens(pattern)
    if not tokens:
        return None
    return [
        letters
        for name, low, high, literal in tokens
        for letters in [literal or _ALPHABETS[name]] * int(high or low or 1)
    ]


def _wrong(column: Column) -> list[object]:
    """이 열에 적으면 안 되는 값들."""
    if column.target:
        return ["없는 값"]
    if column.choices:
        return ["모르는 값"]
    if column.type in _WRONG:
        return [_WRONG[column.type]]
    values: list[object] = ["?"] if column.pattern else []
    required = not column.nullable and column.default == "-"
    return [*values, *([None] if required else [])]


def _cases(form: Form) -> list[tuple[str, object]]:
    return [
        (header, value)
        for header, _, column in form.columns
        for value in (_wrong(column) if column else ["모르는 값"])
    ]


def _columns(form: Form) -> list[tuple[str, str, dict[object, str]]]:
    """(머리글, 읽을 값, 표시 이름). 외래 키는 가리키는 자료의 읽을 수 있는 키다."""
    made: list[tuple[str, str, dict[object, str]]] = []
    for header, name, column in form.columns:
        labels: dict[object, str] = dict(column.choices) if column else {}
        if column is None or column.type == "bool":
            labels = {True: "예", False: "아니오"}
        if column and column.target:
            key = form.entities[column.target].key
            name = f"{name}.{key.name if key else 'id'}"
        made.append((header, name, labels))
    return made


def _sorted(forms: Sequence[Form]) -> tuple[list[Form], bool]:
    """가리키는 자료가 먼저 오게 놓는다. 서로 가리키면 놓지 못한다."""
    left, placed = list(forms), list[Form]()
    while left:
        waiting = {form.entity.table for form in left}
        ready = [f for f in left if not waiting & {c.target for c in f.entity.columns}]
        if not ready:
            return [*placed, *left], False
        placed += ready
        left = [form for form in left if form not in ready]
    return placed, True


def _can_move(forms: Sequence[Form], entities: Sequence[Entity]) -> bool:
    """규칙을 지키는 자료를 지어내고 양식만으로 옮길 수 있는가."""
    tables = {form.entity.table for form in forms}
    used = {c.target for f in forms for c in f.entity.columns if c.target} - tables
    plain = {e.table for e in entities if not any(c.target for c in e.columns)}
    patterns = [c.pattern for f in forms for c in f.entity.columns if c.pattern]
    return used <= plain and all(alphabets(pattern) for pattern in patterns)


def _form_line(form: Form) -> str:
    entity = form.entity
    return (
        f'    Form("{entity.label}", "{resource(entity)}", {entity.model}, '
        f"crud.create_{entity.name}, crud.update_{entity.name}, "
        f"serializers.{entity.schema}UpdateSerializer),"
    )


def _shown(value: object) -> str:
    """ruff 가 바꾸지 않게 큰따옴표로 적는다."""
    return re.sub(r"'([^'\"]*)'", r'"\1"', repr(value))


def render_excel_tests(app: str, forms: Sequence[Form], entities: Sequence[Entity]) -> str:
    """가져올 수 있는 양식마다 시험을 찍는다. 그런 양식이 없으면 빈 글."""
    placed, acyclic = _sorted([form for form in forms if form.imports])
    if not placed:
        return ""
    columns = [c for form in placed for c in form.entity.columns if c.pattern]
    keys = {c.name: letters for c in columns if (letters := alphabets(c.pattern))}
    head = _HEAD.format(
        app=app,
        models=", ".join(sorted(form.entity.model for form in placed)),
        forms="\n".join(_form_line(form) for form in placed),
        keys=_shown(keys),
        columns=_shown({form.entity.label: _columns(form) for form in placed}),
        wrong=_shown({form.entity.label: _cases(form) for form in placed}),
    )
    return head + (_MOVE if acyclic and _can_move(placed, entities) else "")
