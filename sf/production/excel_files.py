"""ERD 의 "엑셀 양식과 컬럼 대응" 표에서 업무 앱의 excel.py 를 찍는다."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sf.production.blueprint import Column, Entity, UnsupportedSpec

_SECTION_RE = re.compile(r"^## [^\n]*엑셀 양식[^\n]*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
_COLUMN_RE = re.compile(r"([^`→]+)→`(\w+)`(?:\([^)]*\))?")
_SYSTEM_RE = re.compile(r"`(\w+)`(?:→`\1`)?")
_SYSTEM = ["id", "row_version", "updated_at"]
_EXPORT_PATH = "/api/v1/{resource}/export.xlsx"
_NOTICE = "공장이 명세에서 찍은 코드다. 고칠 일은 명세에서 고친다."


@dataclass(frozen=True)
class Form:
    """양식 하나. columns 는 (머리글, 필드 이름, ERD 열) 이고 삭제 표시는 ERD 열이 없다."""

    entity: Entity
    entities: Mapping[str, Entity]
    imports: bool
    columns: tuple[tuple[str, str, Column | None], ...]


def read_forms(erd: str, entities: Sequence[Entity]) -> tuple[Form, ...]:
    """양식 표를 읽는다. 표가 없으면 엑셀 코드를 찍지 않는다."""
    section = _SECTION_RE.search(erd)
    if section is None:
        return ()
    rows = [line for line in section[1].splitlines() if line.startswith("|")][2:]
    return tuple(_form(row, entities) for row in rows)


def _form(row: str, entities: Sequence[Entity]) -> Form:
    cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
    if len(cells) != 4:
        raise UnsupportedSpec(f"엑셀 양식 표의 칸 수가 다름: {row}")
    label, _, imported, listed = cells
    entity = next((e for e in entities if e.label == label), None)
    if entity is None:
        raise UnsupportedSpec(f"엑셀 양식 {label}: 같은 이름의 자료가 없음")
    items = [item.strip() for item in re.split(r",\s*(?![^(]*\))", listed)]
    system = [match[1] for item in items if (match := _SYSTEM_RE.fullmatch(item))]
    if system != _SYSTEM:
        raise UnsupportedSpec(f"엑셀 양식 {label}: 앞 세 열은 {', '.join(_SYSTEM)} 이어야 함")
    columns = tuple(_picked(entity, i) for i in items if not _SYSTEM_RE.fullmatch(i))
    form = Form(entity, {e.table: e for e in entities}, imported.startswith("예"), columns)
    if form.imports:
        _require_all(form)
    return form


def _picked(entity: Entity, item: str) -> tuple[str, str, Column | None]:
    match = _COLUMN_RE.fullmatch(item)
    if match is None:
        raise UnsupportedSpec(f"엑셀 양식 {entity.label}: 모르는 열 표기 {item}")
    header, physical = match[1].strip(), match[2]
    if physical == "is_deleted":
        return header, physical, None
    column = next((c for c in entity.columns if c.column == physical), None)
    if column is None:
        raise UnsupportedSpec(f"엑셀 양식 {entity.label}: ERD에 없는 열 {physical}")
    if column.nullable and (column.choices or column.type == "bool"):
        raise UnsupportedSpec(f"엑셀 양식 {entity.label}: 비울 수 있는 선택지 {physical}")
    return header, column.name, column


def _require_all(form: Form) -> None:
    """가져오는 양식에 열이 빠지면 새 행을 등록할 수 없다."""
    entity = form.entity
    if not entity.update_api:
        raise UnsupportedSpec(f"엑셀 양식 {entity.label}: 수정 API가 없어 가져올 수 없음")
    missing = {c.name for c in entity.columns} | {"is_deleted"}
    missing -= {name for _, name, _ in form.columns}
    if missing:
        listed = ", ".join(sorted(missing))
        raise UnsupportedSpec(f"엑셀 양식 {entity.label}: 빠진 열 {listed}")


def _column_code(form: Form, header: str, name: str, column: Column | None) -> str:
    if column is None or column.type == "bool":
        return f'yes_no("{header}", "{name}")'
    if column.target:
        target = form.entities[column.target]
        key = target.key.name if target.key else "id"
        optional = ", required=False" if column.nullable else ""
        made = f'"{header}", "{name}", target={target.model}, key="{key}"{optional}'
        return f"Reference({made})"
    if column.choices:
        return f'choice("{header}", "{name}", {form.entity.model}.{name.capitalize()}.choices)'
    kind = {"integer": "number", "date": "Column", "time": "clock"}.get(column.type, "text")
    return f'{kind}("{header}", "{name}")'


def _form_code(form: Form) -> str:
    entity = form.entity
    upper, one = entity.name.upper(), entity.name
    listed = "\n".join(f"    {_column_code(form, *column)}," for column in form.columns)
    made = f"{upper}_COLUMNS, {entity.schema}UpdateSerializer, create_{one}, update_{one}"
    write = f"writer({made})" if form.imports else "refuse"
    return f"""{upper}_COLUMNS = (
{listed}
)
{upper}_FORM = ExcelForm(
    name="{entity.label}",
    title="{entity.label}",
    version=settings.FORM_VERSION,
    model={entity.model},
    columns={upper}_COLUMNS,
    write={write},
)
"""


def _resource(entity: Entity) -> str:
    return entity.plural.replace("_", "-")


def _operation(forms: Sequence[Form], swagger: Mapping[str, Any]) -> Mapping[str, Any]:
    """스웨거의 내보내기 API. 자원 이름이 양식과 같아야 한다."""
    found: Mapping[str, Any] = swagger["paths"].get(_EXPORT_PATH, {}).get("get", {})
    if not found:
        raise UnsupportedSpec(f"엑셀 양식이 있는데 스웨거에 {_EXPORT_PATH} 이 없음")
    named = [p["schema"].get("enum", []) for p in found["parameters"] if p["name"] == "resource"]
    wanted = [_resource(form.entity) for form in forms]
    if named != [wanted]:
        raise UnsupportedSpec(f"내보내기 자원이 다름: 스웨거 {named}, 양식 {wanted}")
    return found


def _view_code(forms: Sequence[Form], operation: Mapping[str, Any]) -> str:
    lines = []
    for form in forms:
        entity = form.entity
        rows = f"lambda filters: list_{entity.plural}(filters, include_deleted=True)"
        lines.append(
            f'    "{_resource(entity)}": '
            f"({entity.name.upper()}_FORM, {entity.schema}QuerySerializer, {rows}),"
        )
    listed = "\n".join(lines)
    req = ", ".join(f'"{name}"' for name in operation.get("x-req", []))
    return f'''# 삭제 표시를 전하려면 삭제된 행도 내보낸다.
EXPORTS: dict[str, tuple[ExcelForm, type[Serializer], Callable[[Any], QuerySet[Any]]]] = {{
{listed}
}}


class ExportAPIView(BusinessAPIView):
    """목록과 같은 조건으로 엑셀을 내보낸다."""

    @extend_schema(
        operation_id="{operation["operationId"]}",
        parameters=[
            OpenApiParameter(
                "resource", OpenApiTypes.STR, OpenApiParameter.PATH, enum=list(EXPORTS)
            )
        ],
        responses={{(200, XLSX): OpenApiTypes.BINARY, 404: ErrorSerializer}},
        extensions={{"x-req": [{req}]}},
    )
    def get(self, request: Request, resource: str) -> HttpResponse:
        """{operation["operationId"]}: 조건에 맞는 행을 쪽 나눔 없이 모두 내보낸다."""
        if resource not in EXPORTS:
            raise NotFound("내보낼 수 없는 자원입니다.")
        form, query, rows = EXPORTS[resource]
        return export_response(form, rows(read_filters(request, query)))
'''


_IMPORTS = """from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.db.models import QuerySet
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.serializers import Serializer

from apps.core.api.base import BusinessAPIView, read_filters
"""
_HELPERS = ("Reference", "choice", "clock", "number", "refuse", "text", "writer", "yes_no")


def render_excel(app: str, forms: Sequence[Form], swagger: Mapping[str, Any]) -> str:
    """양식 정의와 내보내기 API."""
    registered = "".join(f"{f.entity.name.upper()}_FORM, " for f in forms if f.imports)
    body = "\n".join(_form_code(form) for form in forms)
    body += f"\nIMPORT_FORMS = ({registered.strip()})\n\n"
    body += _view_code(forms, _operation(forms, swagger))
    domain = "Column, ExcelForm" if re.search(r"(?<!\w)Column\(", body) else "ExcelForm"
    helpers = ", ".join(n for n in _HELPERS if re.search(rf"(?<!\w){n}\b(?!\")", body))
    lines = [
        f"from apps.core.domain import {domain}",
        f"from apps.core.excel.columns import {helpers}",
        "from apps.core.excel.views import XLSX, export_response",
        "from apps.core.http import ErrorSerializer",
    ]
    models = {f.entity.model for f in forms} | set(re.findall(r"target=(\w+)", body))
    sources = {
        "crud": set(re.findall(r"\b(?:create|update)_\w+", body)),
        "models": models,
        "queries": set(re.findall(r"\blist_\w+", body)),
        "serializers": set(re.findall(r"\b\w+(?:Update|Query)Serializer\b", body)),
    }
    lines += [
        f"from apps.{app}.{module} import {', '.join(sorted(names))}"
        for module, names in sources.items()
        if names
    ]
    head = f'"""엑셀 양식과 내보내기.\n\n{_NOTICE}\n"""\n\n{_IMPORTS}'
    return head + "\n".join(lines) + "\n\n" + body


def with_export_url(urls: str, app: str) -> str:
    """urls.py 에 내보내기 주소를 더한다."""
    urls = urls.replace(f"from apps.{app} import api\n", f"from apps.{app} import api, excel\n")
    line = '    path("<str:resource>/export.xlsx", excel.ExportAPIView.as_view()),\n'
    return urls.removesuffix("]\n") + line + "]\n"
