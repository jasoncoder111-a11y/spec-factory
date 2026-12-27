"""새 업무 앱 하나의 파일을 모두 찍는다: 모델·도메인·빈칸·쓰기·조회·입력 검사·API·주소."""

from __future__ import annotations

import json
import re
import textwrap
from collections.abc import Mapping, Sequence
from typing import Any

from sf.production.blueprint import (
    DERIVED,
    Column,
    Entity,
    UnsupportedSpec,
    read_entities,
    schema_models,
)
from sf.production.excel_files import read_forms, render_excel, with_export_url
from sf.production.excel_tests import EXCEL_TESTS, render_excel_tests
from sf.production.rule_tests import RULE_TESTS, render_rule_tests
from sf.production.scaffold import (
    render_crud,
    render_fixed_rules,
    render_queries,
    render_rules,
)
from sf.production.screen_files import render_screens

_NOTICE = "공장이 명세에서 찍은 코드다. 고칠 일은 명세나 rules.py 에서 고친다."
_COMMON = {"id", "row_version", "updated_at", "updated_source", "created_at", "is_deleted"}
_SCALARS = {"boolean": "BooleanField", "integer": "IntegerField"}
_FORMATS = {
    "date": "DateField",
    "time": "TimeField",
    "date-time": "DateTimeField",
    "uuid": "UUIDField",
}
Schema = Mapping[str, Any]


def render_app(app: str, erd: str, swagger_text: str, rules_text: str) -> dict[str, str]:
    """파일 이름 → 내용."""
    entities = read_entities(erd, swagger_text, rules_text, schema_models(erd, swagger_text))
    swagger = json.loads(swagger_text)
    files = {
        "models.py": _models(entities),
        "domain.py": _DOMAIN,
        "rules.py": render_rules(app, entities),
        "crud.py": render_crud(app, entities),
        "queries.py": render_queries(app, entities),
        "serializers.py": _serializers(app, entities, swagger),
        "api.py": _api(app, entities, swagger),
        "urls.py": _urls(app, entities),
        "apps.py": _APPS.format(app=app, name=app.capitalize()),
    }
    fixed = render_fixed_rules(app, entities)
    if fixed:
        files["fixed_rules.py"] = fixed
    forms = read_forms(erd, entities)
    if forms:
        files["excel.py"] = render_excel(app, forms, swagger)
        files["urls.py"] = with_export_url(files["urls.py"], app)
        files["apps.py"] += _READY.format(app=app)
    rule_tests = render_rule_tests(app, entities)
    if rule_tests:
        files[RULE_TESTS] = rule_tests
    excel_tests = render_excel_tests(app, forms, entities)
    if excel_tests:
        files[EXCEL_TESTS] = excel_tests
    files["screens.py"] = render_screens(app, entities, swagger, forms)
    return files


_DOMAIN = f'''"""업무 규칙 위반.

{_NOTICE}
"""

from apps.core.domain import BusinessRuleViolation as CoreViolation


class BusinessRuleViolation(CoreViolation):
    """업무 규칙 위반. API 가 422 와 br_id 로 바꾼다."""

    def __init__(self, message: str, br_id: str) -> None:
        super().__init__(br_id, message)
'''

_APPS = '''"""{app} 앱."""

from django.apps import AppConfig


class {name}Config(AppConfig):
    name = "apps.{app}"
    label = "{app}"
'''


_READY = '''
    def ready(self) -> None:
        """가져올 수 있는 엑셀 양식을 등록한다. 모델이 준비된 뒤에 import 한다."""
        from apps.core.excel.registry import register
        from apps.{app}.excel import IMPORT_FORMS

        for form in IMPORT_FORMS:
            register(form)
'''


# --- models.py ---


def _model_field(entity: Entity, column: Column) -> str:
    if column.target:
        target = entity.models[column.target]
        kind = f'ForeignKey({target}, on_delete=models.PROTECT, related_name="{entity.name}_set"'
        return f"{kind}, null=True, blank=True)" if column.nullable else f"{kind})"
    options = []
    if column.type == "varchar":
        options.append(f"max_length={column.length}")
    if column.choices:
        options.append(f"choices={column.name.capitalize()}.choices")
    if column.unique:
        options.append("unique=True")
    options += _model_default(column)
    kinds = {"varchar": "CharField", "text": "TextField", "date": "DateField"}
    kinds |= {"time": "TimeField"}
    kinds |= {"bool": "BooleanField", "integer": "PositiveIntegerField"}
    if column.type not in kinds:
        raise UnsupportedSpec(f"{entity.table}.{column.column}: 모르는 타입 {column.type}")
    return f"{kinds[column.type]}({', '.join(options)})"


def _model_default(column: Column) -> list[str]:
    if column.nullable:
        return ["null=True", "blank=True"]
    if column.default == "빈 문자열":
        return ["blank=True", 'default=""']
    if column.choices and column.default != "-":
        return [f"default={column.name.capitalize()}.{column.default.upper()}"]
    if column.default in ("true", "false"):
        return [f"default={column.default.capitalize()}"]
    if column.default != "-":
        raise UnsupportedSpec(f"{column.column}: 모르는 기본값 {column.default}")
    return []


def _meaning(column: Column) -> list[str]:
    """ERD 에만 적힌 뜻(거짓이면 폐강 등)을 남긴다. 규칙을 채울 모델은 models.py 만 본다."""
    if column.choices or not re.sub(r"BR-\d+|\W", "", column.note):
        return []
    return [f"    # {line}" for line in textwrap.wrap(f"{column.label}: {column.note}", 44)]


def _model(entity: Entity) -> str:
    lines = [f"class {entity.model}(BaseRecord):"]
    lines.append(f'    """{entity.ent} {entity.label}. {entity.refs}."""')
    for column in entity.columns:
        if column.choices:
            lines += ["", f"    class {column.name.capitalize()}(models.TextChoices):"]
            lines += [f'        {v.upper()} = "{v}", "{label}"' for v, label in column.choices]
    lines.append("")
    for column in entity.columns:
        lines += _meaning(column)
        lines.append(f"    {column.name} = models.{_model_field(entity, column)}")
    lines += ["", "    class Meta:", f'        db_table = "{entity.table}"']
    checks = [c.check for c in entity.columns if c.check]
    if checks:
        lines.append("        constraints = [")
        for left, right, name in checks:
            condition = f'models.Q({left}__gte=models.F("{right}"))'
            lines.append(
                f'            models.CheckConstraint(condition={condition}, name="{name}"),'
            )
        lines.append("        ]")
    shown = entity.key.name if entity.key else "id"
    lines += ["", "    def __str__(self) -> str:", f"        return str(self.{shown})"]
    return "\n".join(lines) + "\n"


def _by_reference(entities: Sequence[Entity]) -> list[Entity]:
    """외래 키가 가리키는 모델이 먼저 오게 늘어놓는다."""
    left, done = list(entities), list[Entity]()
    while left:
        tables = {e.table for e in left}
        ready = [e for e in left if not {c.target for c in e.columns} & (tables - {e.table})]
        if not ready:
            raise UnsupportedSpec(
                "서로 가리키는 외래 키는 찍을 수 없음: " + ", ".join(sorted(tables))
            )
        done += ready
        left = [e for e in left if e not in ready]
    return done


def _models(entities: Sequence[Entity]) -> str:
    head = f'"""업무 모델.\n\n{_NOTICE}\n"""\n\nfrom django.db import models\n\n'
    head += "from apps.core.models import BaseRecord\n\n\n"
    return head + "\n\n".join(_model(e) for e in _by_reference(entities))


# --- serializers.py ---


def _resolved(schema: Schema, swagger: Schema) -> Schema:
    ref = schema.get("$ref", "")
    found: Schema = swagger["components"]["schemas"][ref.rsplit("/", 1)[-1]] if ref else schema
    return found


def _text_field(schema: Schema) -> tuple[str, list[str]]:
    options = [f"max_length={schema['maxLength']}"] if "maxLength" in schema else []
    if "pattern" not in schema:
        return "CharField", options
    # $ 는 끝의 줄바꿈을 놓치므로 \Z 로 바꾸고, 앞뒤 공백도 형식 오류로 본다.
    pattern = re.sub(r"\$$", r"\\Z", schema["pattern"])
    return "RegexField", [f'r"{pattern}"', *options, "trim_whitespace=False"]


def _field(schema: Schema, required: bool, target: str = "", blank: bool = False) -> str:
    """입력 칸 하나. target 이 있으면 그 모델의 행을 고르는 칸이다."""
    if "enum" in schema:
        values = ", ".join(f'"{value}"' for value in schema["enum"])
        kind, options = "ChoiceField", [f"choices=[{values}]"]
    elif target:
        rows = f"{target}.objects.filter(is_deleted=False)"
        kind, options = "PrimaryKeyRelatedField", [f"queryset={rows}"]
    elif schema.get("format") in _FORMATS:
        kind, options = _FORMATS[schema["format"]], []
        if kind == "TimeField":  # 기본 읽기는 24:00 을 말없이 00:00 으로 바꾼다
            options.append('input_formats=["%H:%M", "%H:%M:%S"]')
    elif schema.get("type") in _SCALARS:
        kind, options = _SCALARS[schema["type"]], _bounds(schema)
    else:
        kind, options = _text_field(schema)
        options += ["allow_blank=True"] if blank else []
    if "default" in schema:
        options.append(f"default={schema['default']!r}")
    elif not required:
        options.append("required=False")
    options += ["allow_null=True"] if schema.get("nullable") else []
    return f"serializers.{kind}({', '.join(options)})"


def _bounds(schema: Schema) -> list[str]:
    names = (("minimum", "min_value"), ("maximum", "max_value"))
    return [f"{option}={schema[key]}" for key, option in names if key in schema]


def _input(entity: Entity, name: str, swagger: Schema) -> str:
    schema = swagger["components"]["schemas"][name]
    required = set(schema.get("required", []))
    columns = {c.name: c for c in entity.columns}
    lines = [f"class {name}Serializer(serializers.Serializer):", f'    """스웨거 {name}."""', ""]
    for field, raw in schema["properties"].items():
        column = columns.get(field)
        if column is None and field not in _COMMON:
            raise UnsupportedSpec(f"{name}.{field}: ERD에 없는 입력")
        target = entity.models[column.target] if column and column.target else ""
        blank = column is not None and column.default == "빈 문자열"
        made = _field(_resolved(raw, swagger), field in required, target, blank)
        lines.append(f"    {field} = {made}")
    return "\n".join(lines) + "\n"


def _output(entity: Entity, swagger: Schema) -> str:
    properties = swagger["components"]["schemas"][entity.schema]["properties"]
    targets = {c.target: c.name for c in entity.columns if c.target}
    lines = [f"class {entity.schema}Serializer(serializers.ModelSerializer):"]
    lines += [f'    """스웨거 {entity.schema}. 파생 값은 queries 가 붙인다."""', ""]
    for name, raw in properties.items():
        text = raw.get("description") or ""
        if not text.startswith(DERIVED):
            continue
        source = re.fullmatch(rf"{DERIVED}: (\w+)\.(\w+)", text)
        schema = _resolved(raw, swagger)
        kind = _SCALARS.get(schema.get("type", ""), "CharField")
        kind = _FORMATS.get(schema.get("format", ""), kind)
        path = f'source="{targets[source[1]]}.{source[2]}", ' if source else ""
        lines.append(f"    {name} = serializers.{kind}({path}read_only=True)")
    names = ", ".join(f'"{name}"' for name in properties)
    lines += [
        "",
        "    class Meta:",
        f"        model = {entity.model}",
        f"        fields = [{names}]",
    ]
    return "\n".join(lines) + "\n"


def _query(entity: Entity, swagger: Schema) -> str:
    lines = [f"class {entity.schema}QuerySerializer(serializers.Serializer):"]
    lines += [f'    """{entity.listing.api} 검색 조건."""', ""]
    for param in _collection(entity, swagger)["get"].get("parameters", []):
        made = _field(_resolved(param["schema"], swagger), False, blank=param["name"] == "q")
        lines.append(f"    {param['name']} = {made}")
    return "\n".join(lines) + "\n"


def _page(entity: Entity) -> str:
    return f'''class {entity.schema}PageSerializer(serializers.Serializer):
    """스웨거 {entity.schema}Page."""

    count = serializers.IntegerField(min_value=0)
    results = {entity.schema}Serializer(many=True)
'''


def _serializers(app: str, entities: Sequence[Entity], swagger: Schema) -> str:
    blocks = []
    for entity in entities:
        blocks += [_output(entity, swagger), _page(entity), _query(entity, swagger)]
        blocks.append(_input(entity, f"{entity.schema}Create", swagger))
        if entity.update_api:
            blocks.append(_input(entity, f"{entity.schema}Update", swagger))
    models = ", ".join(sorted({e.model for e in entities}))
    head = f'"""입력 검사와 응답 모양. 이름은 스웨거와 같다.\n\n{_NOTICE}\n"""\n\n'
    head += (
        f"from rest_framework import serializers\n\nfrom apps.{app}.models import {models}\n\n\n"
    )
    return head + "\n\n".join(blocks)


# --- api.py · urls.py ---


def _path(entity: Entity) -> str:
    return entity.plural.replace("_", "-")


def _collection(entity: Entity, swagger: Schema) -> Schema:
    found: Schema = next(
        item for path, item in swagger["paths"].items() if path.endswith(f"/{_path(entity)}")
    )
    if "get" not in found:
        raise UnsupportedSpec(f"{entity.table}: 목록 API가 없음")
    return found


def _documented(operation: Schema, success: str, errors: str, extra: str) -> str:
    req = ", ".join(f'"{name}"' for name in operation.get("x-req", []))
    return f"""    @extend_schema(
        operation_id="{operation["operationId"]}",
        {extra},
        responses=responses({success}, {errors}),
        extensions={{"x-req": [{req}]}},
    )"""


def _views(entity: Entity, swagger: Schema) -> str:
    name, model, one = entity.schema, entity.model, entity.name
    item = _collection(entity, swagger)
    listing = _documented(
        item["get"], f"{name}PageSerializer", "400", f"parameters=[{name}QuerySerializer]"
    )
    creating = _documented(
        item["post"],
        f"{name}Serializer",
        "400, 403, 422, status=201",
        f"request={name}CreateSerializer",
    )
    text = f'''class {name}CollectionAPIView(BusinessAPIView):
    """{entity.label} 목록·등록."""

{listing}
    def get(self, request: Request) -> Response:
        """{item["get"]["operationId"]}: {entity.label} 목록."""
        filters = read_filters(request, {name}QuerySerializer)
        rows = list_{entity.plural}(filters)
        return Response({name}PageSerializer(page_of(rows, filters)).data)

{creating}
    def post(self, request: Request) -> Response:
        """{item["post"]["operationId"]}: {entity.label} 등록."""
        {one} = create_{one}(**validated(request, {name}CreateSerializer))
        return Response({name}Serializer(get_{one}({one}.pk)).data, status=201)
'''
    if not entity.update_api:
        return text
    patch = next(
        methods["patch"]
        for methods in swagger["paths"].values()
        if methods.get("patch", {}).get("operationId") == entity.update_api
    )
    updating = _documented(
        patch, f"{name}Serializer", "400, 403, 404, 409, 422", f"request={name}UpdateSerializer"
    )
    return f'''{text}

class {name}DetailAPIView(BusinessAPIView):
    """{entity.label} 수정."""

{updating}
    def patch(self, request: Request, pk: uuid.UUID) -> Response:
        """{entity.update_api}: {entity.label} 수정·삭제 표시."""
        with transaction.atomic():
            {one} = find_row({model}.objects.all(), pk, "{entity.label}: 찾을 수 없습니다.")
            update_{one}({one}, **changes_of(request, {name}UpdateSerializer, {one}))
        return Response({name}Serializer(get_{one}(pk)).data)
'''


_API_IMPORTS = """import uuid

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.api.base import BusinessAPIView
from apps.core.api.base import changes_of
from apps.core.api.base import find_row
from apps.core.api.base import page_of
from apps.core.api.base import read_filters
from apps.core.api.base import responses
from apps.core.api.base import validated
"""


def _api(app: str, entities: Sequence[Entity], swagger: Schema) -> str:
    body = "\n\n".join(_views(e, swagger) for e in entities)
    sources = {
        "crud": r"\b(?:create|update)_\w+(?=\()",
        "queries": r"\b(?:list|get)_\w+(?=\()",
        "models": r"\b\w+(?=\.objects)",
        "serializers": r"\b\w+Serializer\b",
    }
    lines = [
        f"from apps.{app}.{module} import {name}"
        for module, pattern in sources.items()
        for name in sorted(set(re.findall(pattern, body)))
    ]
    head = f'"""업무 API.\n\n{_NOTICE}\n"""\n\n{_API_IMPORTS}'
    return head + "\n".join(lines) + "\n\n\n" + body


def _urls(app: str, entities: Sequence[Entity]) -> str:
    lines = []
    for entity in entities:
        path = _path(entity)
        lines.append(f'    path("{path}", api.{entity.schema}CollectionAPIView.as_view()),')
        if entity.update_api:
            lines.append(
                f'    path("{path}/<uuid:pk>", api.{entity.schema}DetailAPIView.as_view()),'
            )
    head = f'"""업무 API 주소.\n\n{_NOTICE}\n"""\n\nfrom django.urls import URLPattern, path\n\n'
    head += f"from apps.{app} import api\n\nurlpatterns: list[URLPattern] = [\n"
    return head + "\n".join(lines) + "\n]\n"


# --- 프로젝트 설정에 앱 연결 ---


def _insert_after(text: str, anchor: str, line: str) -> str:
    if line in text:
        return text
    if text.count(anchor) != 1:
        raise UnsupportedSpec(f"넣을 자리를 찾지 못함: {anchor.strip()}")
    return text.replace(anchor, anchor + line)


def wire_settings(text: str, app: str) -> str:
    """config/settings/base.py 의 INSTALLED_APPS 에 앱을 넣는다."""
    return _insert_after(text, '    "apps.core",\n', f'    "apps.{app}",\n')


def wire_urls(text: str, app: str) -> str:
    """config/urls.py 에 업무 API 와 화면을 붙인다."""
    anchor = '    path("api/v1/core/", include("apps.core.api.urls")),\n'
    api = f'    path("api/v1/", include("apps.{app}.urls")),\n'
    screens = f'    path("", include("apps.{app}.screens")),\n'
    return _insert_after(_insert_after(text, anchor, api), api, screens)


def wire_contract(text: str, app: str) -> str:
    """.importlinter 에 찍은 앱의 레이어 계약을 넣는다. 이미 있으면 새것으로 바꾼다."""
    title = f"[importlinter:contract:{app}-layers]"
    start = text.find(title)
    if start >= 0:
        end = text.find("[importlinter:", start + 1)
        text = text[:start] + (text[end:] if end >= 0 else "")
    layers = (
        "(screens)",
        "api | (excel)",
        "serializers",
        "crud | queries",
        "rules",
        "(fixed_rules)",
        "domain",
        "models",
    )
    listed = "\n".join(f"    {layer}" for layer in layers)
    return f"""{text.rstrip()}

{title}
name = {app} 레이어
type = layers
containers =
    apps.{app}
layers =
{listed}
"""
