"""openpyxl 엑셀 읽기·쓰기 (T-17, F-16, AC-16.1, AC-16.2, AC-16.5, BR-26, BR-27, ERD §5.2).

수식은 계산하지 않고 문자열로 다룬다(BR-27, NFR-07). 업무 규칙은 services 가 맡는다.
"""

import io
import uuid
import zipfile
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any, cast

from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db.models import Field, ForeignObjectRel
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import Cell, MergedCell
from openpyxl.styles import PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from apps.core.domain import (
    ROW_ERROR_KEY,
    Column,
    ExcelForm,
    FormVersionMismatch,
    PcIdentity,
    SheetData,
    SheetRow,
    UnreadableFile,
    as_install_id,
    escape_control,
    escape_formula,
    unescape_control,
    unescape_formula,
)
from apps.core.models import BaseRecord, ImportLog

META_SHEET = "_meta"
SYSTEM_HEADERS = ("id", "row_version", "updated_at")
ISSUE_HEADERS = ("행 번호", "id", "구분", "BR", "사유")
# 작은 파일이 메모리를 다 쓰지 못하게 막는 상한. 빈 칸도 셀로 읽히므로 행 수를 먼저 본다.
MAX_UNPACKED_BYTES = 64 * 1024 * 1024
MAX_ROWS = 50_000
META_ROWS = 20
LOCKED_FILL = PatternFill(fill_type="solid", start_color="D9D9D9", end_color="D9D9D9")


def _cell_value(value: object) -> object:
    """엑셀에 쓸 값: UUID 는 문자열, 시간대 있는 시각은 tz 없는 UTC, 수식은 문자열 (T-17).

    B20261221084755-03 A04-02: = 나 ' 로 시작하는 글자는 앞에 ' 를 붙여 _raw 가 되돌린다.
    엑셀에 담을 수 없는 제어 문자는 _xHHHH_ 로 적고 _raw 가 되돌린다.
    """
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return escape_control(escape_formula(value))


def _to_bytes(book: Workbook) -> bytes:
    """통합 문서를 xlsx 바이트로 (T-17, F-16)."""
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def write_export(
    form: ExcelForm, records: Iterable[BaseRecord], pc: PcIdentity, now: datetime
) -> bytes:
    """양식대로 내보내기 파일을 만든다 (T-17, API-C09, AC-16.1, AC-16.5, ERD §5.2).

    G2-01 K-07: _meta 의 source_pc 는 설치 ID, source_pc_name 은 사람이 읽을 컴퓨터 이름이다.
    """
    book = Workbook()
    sheet = cast(Worksheet, book.active)
    sheet.title = form.title
    sheet.append([*SYSTEM_HEADERS, *(c.header for c in form.columns)])
    for record in records:
        system = [record.id, record.row_version, record.updated_at]
        fields = [c.read(record) for c in form.columns]
        sheet.append([_cell_value(v) for v in [*system, *fields]])
    for column in sheet.iter_cols(max_col=len(SYSTEM_HEADERS)):
        for cell in column:
            cell.fill = LOCKED_FILL
    meta = book.create_sheet(META_SHEET)
    meta.append(["form_name", form.name])
    meta.append(["form_version", form.version])
    meta.append(["source_pc", pc.id])
    meta.append(["source_pc_name", pc.name])
    meta.append(["exported_at", now.isoformat()])
    meta.sheet_state = "hidden"
    return _to_bytes(book)


def _meta(book: Workbook, form: ExcelForm) -> dict[Any, Any]:
    """_meta 시트를 읽고 양식 이름·버전을 확인한다 (T-17, AC-16.5, BR-26)."""
    if META_SHEET not in book.sheetnames:
        raise FormVersionMismatch(form.version, None)
    meta = {
        row[0].value: row[1].value
        for row in book[META_SHEET].iter_rows(max_row=META_ROWS, max_col=2)
    }
    version = meta.get("form_version")
    if meta.get("form_name") != form.name or str(version) != str(form.version):
        raise FormVersionMismatch(form.version, version)
    return meta


def _source_pc(meta: dict[Any, Any]) -> PcIdentity:
    """_meta 의 내보낸 PC (G2-01, K-07, AC-16.4).

    옛 파일은 source_pc 에 컴퓨터 이름만 있다. 설치 ID 는 모름("")이고 그 이름을 보이기만 한다.
    """
    raw = meta.get("source_pc")
    pc_id = as_install_id(raw)
    name = meta.get("source_pc_name") or ("" if pc_id else raw)
    return PcIdentity(pc_id, str(name or ""))


def _raw(cell: Cell | MergedCell) -> object:
    """셀 값을 계산 없이 읽는다. 수식 셀은 수식 문자열 그대로 (T-17, BR-27).

    B20261221084755-03 A04-02: _cell_value 가 붙인 앞 ' 하나만 뗀다(' 뒤에 = 나 ' 일 때).
    """
    if cell.data_type == "f":
        return str(cell.value)
    return unescape_formula(unescape_control(cell.value))


def _convert(field: Field | ForeignObjectRel, value: object) -> object:
    """모델 필드 형식으로 바꾼다. 빈 칸은 문자열 필드면 "" (T-17, AC-16.1)."""
    if not isinstance(field, Field):
        raise FieldDoesNotExist(f"{field.name} 은 값을 적는 열이 아닙니다")
    if value is None and field.empty_strings_allowed and not field.null:
        return ""
    return field.to_python(value)


def _value(form: ExcelForm, column: Column, raw: object) -> object:
    """셀 값 하나를 write 가 받을 값으로 바꾼다 (T-17, AC-16.1)."""
    try:
        if column.from_cell:
            return column.from_cell(raw)
        return _convert(form.model._meta.get_field(column.field), raw)
    except ValidationError as error:
        raise ValueError(f"{column.header}: {' '.join(error.messages)}") from error
    except (TypeError, OverflowError) as error:
        raise ValueError(f"{column.header} 칸의 형식이 맞지 않습니다.") from error


def _positions(sheet: Worksheet, form: ExcelForm) -> dict[str, int]:
    """머리글 → 열 위치. 양식 열이 빠졌으면 다른 양식으로 본다 (T-17, BR-26)."""
    headers = [c.value for c in sheet[1]]
    wanted = [*SYSTEM_HEADERS, *(c.header for c in form.columns)]
    missing = [h for h in wanted if h not in headers]
    if missing:
        raise FormVersionMismatch(form.version, f"빠진 열: {', '.join(missing)}")
    return {h: headers.index(h) for h in wanted}


def _utc(raw: object) -> datetime | None:
    """updated_at 셀을 UTC 시각으로 읽는다. 시각이 아니면 None (T-21, AC-16.4).

    행을 거부하지 않는다. 값은 읽을 수 있으니 충돌로 사용자에게 묻는다.
    """
    if not isinstance(raw, datetime):
        return None
    return raw.replace(tzinfo=UTC)  # write_export 가 tz 없는 UTC 로 쓴다


def _row(
    form: ExcelForm, number: int, cells: Sequence[Cell | MergedCell], at: dict[str, int]
) -> SheetRow:
    """데이터 행 하나를 변환한다. 실패하면 values 에 __error__ (T-17, AC-16.2)."""
    raw_id, raw_version = cells[at["id"]].value, cells[at["row_version"]].value
    try:
        record_id = uuid.UUID(str(raw_id)) if raw_id not in (None, "") else None
        row_version = int(str(raw_version)) if raw_version not in (None, "") else None
        values = {c.field: _value(form, c, _raw(cells[at[c.header]])) for c in form.columns}
    except (ValueError, ValidationError, FieldDoesNotExist) as error:
        return SheetRow(number, None, None, {ROW_ERROR_KEY: f"값을 읽을 수 없습니다: {error}"})
    updated_at = _utc(cells[at["updated_at"]].value)
    return SheetRow(number, record_id, row_version, values, updated_at)


def _open(data: bytes) -> Workbook:
    """통합 문서를 연다. 깨졌거나 압축을 풀면 너무 큰 파일은 UnreadableFile (T-17, API-C06)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unpacked = sum(item.file_size for item in archive.infolist())
        if unpacked > MAX_UNPACKED_BYTES:
            raise UnreadableFile("파일 내용이 너무 큽니다. 행을 나눠 여러 파일로 가져오세요.")
        return load_workbook(io.BytesIO(data), data_only=False)
    except UnreadableFile:
        raise
    except Exception as error:  # 깨진 위치에 따라 zip·zlib·XML·openpyxl 예외가 제각각이다
        raise UnreadableFile("xlsx 파일을 읽을 수 없습니다.") from error


def read_import(data: bytes, form: ExcelForm) -> SheetData:
    """가져올 파일을 읽는다. 수식은 계산하지 않는다 (T-17, API-C06, AC-16.5, BR-26, BR-27)."""
    book = _open(data)
    meta = _meta(book, form)
    sheet = cast(Worksheet, book.worksheets[0])
    if sheet.max_row > MAX_ROWS:
        raise UnreadableFile(
            f"{MAX_ROWS:,}행까지만 읽을 수 있습니다. 마지막 행이 {sheet.max_row:,}행입니다. "
            "아래쪽 빈 행을 지우고 다시 저장하세요."
        )
    at = _positions(sheet, form)
    rows = tuple(
        _row(form, cells[0].row or 0, cells, at)
        for cells in sheet.iter_rows(min_row=2, max_col=max(at.values()) + 1)
        if any(c.value not in (None, "") for c in cells)
    )
    pc = _source_pc(meta)
    return SheetData(form.name, form.version, pc.id, rows, pc.name)


def write_issues(log: ImportLog) -> bytes:
    """거부·충돌 행 오류 목록 엑셀 (T-17, API-C08, AC-16.2)."""
    book = Workbook()
    sheet = cast(Worksheet, book.active)
    sheet.title = "오류 목록"
    sheet.append(list(ISSUE_HEADERS))
    for issue in log.issues.order_by("row_number"):
        record_id = str(issue.record_id) if issue.record_id else ""
        values = [issue.row_number, record_id, issue.kind, issue.br_id, issue.message]
        sheet.append([_cell_value(v) for v in values])
    return _to_bytes(book)


def has_macro(data: bytes) -> bool:
    """매크로(vbaProject.bin)가 든 통합 문서인지 본다 (T-17, 7-cli-spec §7: xlsm 거부)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return any(name.lower().endswith("vbaproject.bin") for name in archive.namelist())
    except zipfile.BadZipFile:
        return False
