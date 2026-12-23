"""증거 묶음의 파일 형식: XLSX, YAML, CycloneDX (T-29, PRD §7.4). 표준 라이브러리만 쓴다."""

from __future__ import annotations

import io
import json
import re
import uuid
import zipfile
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote
from xml.sax.saxutils import escape  # nosec B406 — 쓰기만 하고 읽지 않는다

from sf.release.domain import Component, normalize_name

Sheet = tuple[str, Sequence[Sequence[str]]]
MAX_CELL = 32_767  # 엑셀 칸 하나의 글자 수 상한
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)  # 같은 내용이면 같은 바이트가 되게 한다
_NOT_XML_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_STYLES = (
    f'{_HEAD}<styleSheet xmlns="{_MAIN}">'
    '<fonts count="2"><font><sz val="11"/><name val="맑은 고딕"/></font>'
    '<font><b/><sz val="11"/><name val="맑은 고딕"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border/></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="2">'
    '<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
    '<alignment vertical="top" wrapText="1"/></xf>'
    '<xf numFmtId="49" fontId="1" fillId="0" borderId="0" xfId="0"/></cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>"
)


def _column(index: int) -> str:
    """0 → A, 26 → AA."""
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _cell(row: int, column: int, value: str) -> str:
    """글자 칸. 수식으로 읽히지 않게 모두 inlineStr 로 쓴다."""
    text = escape(_NOT_XML_RE.sub("", value)[:MAX_CELL])
    style = 1 if row == 1 else 0
    return (f'<c r="{_column(column)}{row}" s="{style}" t="inlineStr">'
            f'<is><t xml:space="preserve">{text}</t></is></c>')  # fmt: skip


def _sheet(rows: Sequence[Sequence[str]]) -> str:
    body = "".join(
        f'<row r="{n}">' + "".join(_cell(n, c, v) for c, v in enumerate(row)) + "</row>"
        for n, row in enumerate(rows, start=1)
    )
    width = max(len(row) for row in rows)
    return (f'{_HEAD}<worksheet xmlns="{_MAIN}"><sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            f'</sheetView></sheetViews><cols><col min="1" max="{width}" width="24" '
            f'customWidth="1"/></cols><sheetData>{body}</sheetData>'
            f'<autoFilter ref="A1:{_column(width - 1)}{len(rows)}"/></worksheet>')  # fmt: skip


def _workbook(names: Sequence[str]) -> dict[str, str]:
    numbers = range(1, len(names) + 1)
    sheets = "".join(f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>'
                     for i, n in zip(numbers, names, strict=True))  # fmt: skip
    links = "".join(f'<Relationship Id="rId{i}" Type="{_REL}/worksheet" '
                    f'Target="worksheets/sheet{i}.xml"/>' for i in numbers)  # fmt: skip
    parts = "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
                    f'ContentType="{_TYPE}.worksheet+xml"/>' for i in numbers)  # fmt: skip
    return {
        "[Content_Types].xml": (
            f'{_HEAD}<Types xmlns="{_PACKAGE}/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{_TYPE}.sheet.main+xml"/>'
            f'<Override PartName="/xl/styles.xml" ContentType="{_TYPE}.styles+xml"/>'
            f"{parts}</Types>"
        ),
        "_rels/.rels": (
            f'{_HEAD}<Relationships xmlns="{_PACKAGE}/relationships"><Relationship Id="rId1" '
            f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'{_HEAD}<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>{sheets}</sheets>'
            "</workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'{_HEAD}<Relationships xmlns="{_PACKAGE}/relationships">{links}'
            f'<Relationship Id="rId{len(names) + 1}" Type="{_REL}/styles" Target="styles.xml"/>'
            "</Relationships>"
        ),
        "xl/styles.xml": _STYLES,
    }


def xlsx_bytes(sheets: Sequence[Sheet]) -> bytes:
    """글자만 든 시트들. 첫 줄은 머리글(고정·필터)이다."""
    parts = _workbook([name for name, _ in sheets])
    for number, (_, rows) in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{number}.xml"] = _sheet(rows)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            info = zipfile.ZipInfo(name, _ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, text.encode("utf-8"))
    return stream.getvalue()


def _scalar(value: object) -> str:
    """JSON 표기는 YAML 의 큰따옴표 문자열·숫자·null 로 그대로 읽힌다."""
    text = json.dumps(value, ensure_ascii=False)
    return re.sub("[\x7f-\x9f\u2028\u2029\ufeff]", lambda m: f"\\u{ord(m.group()):04x}", text)


def _yaml_lines(value: object, indent: str) -> list[str]:
    if isinstance(value, Mapping):
        entries = [(f"{indent}{key}:", child) for key, child in value.items()]
    elif isinstance(value, Sequence) and not isinstance(value, str):
        entries = [(f"{indent}-", child) for child in value]
    else:
        return [f"{indent}{_scalar(value)}"]
    lines: list[str] = []
    for head, child in entries:
        if isinstance(child, Mapping | list | tuple) and child:
            lines += [head, *_yaml_lines(child, indent + "  ")]
        else:
            lines.append(f"{head} {_scalar(child)}")
    return lines


def yaml_text(body: Mapping[str, Any]) -> str:
    """사전·목록·값으로 된 YAML. 열쇠는 영문 이름만 쓴다."""
    return "\n".join(_yaml_lines(body, "")) + "\n"


def yaml_values(text: str) -> dict[str, Any]:
    """yaml_text 가 쓴 글의 맨 바깥 값들. 목록·사전인 열쇠는 뺀다."""
    pairs = (line.split(": ", 1) for line in text.splitlines() if re.match(r"\w+: ", line))
    return {key: json.loads(value) for key, value in pairs}


def _license(component: Component) -> list[dict[str, Any]]:
    return [{"license": {"name": component.license}}] if component.license else []


def _bom_component(c: Component) -> dict[str, Any]:
    values = {"sf:verdict": c.verdict, "sf:use": c.use, "sf:source": c.source,
              "sf:approved_by": c.approved_by}  # fmt: skip
    body: dict[str, Any] = {
        "type": "library",
        "bom-ref": f"{c.source}:{c.name}@{c.version}",
        "name": c.name,
        "version": c.version,
        "licenses": _license(c),
        "properties": [{"name": k, "value": v} for k, v in values.items() if v],
    }
    if c.source == "wheel":
        version = quote(c.version, safe=".-_~")
        body["purl"] = f"pkg:pypi/{normalize_name(c.name)}@{version}"
    return body


def cyclonedx(project: str, version: str, created_at: str,
              components: Sequence[Component]) -> dict[str, Any]:  # fmt: skip
    """CycloneDX 1.6 JSON. 일련번호는 프로젝트·버전·시각에서 정해진다."""
    serial = uuid.uuid5(uuid.NAMESPACE_URL, f"specfactory/{project}/{version}/{created_at}")
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": f"urn:uuid:{serial}",
        "version": 1,
        "metadata": {
            "timestamp": created_at,
            "component": {"type": "application", "bom-ref": f"app:{project}@{version}",
                          "name": project, "version": version},
        },
        "components": [_bom_component(c) for c in components],
    }  # fmt: skip
