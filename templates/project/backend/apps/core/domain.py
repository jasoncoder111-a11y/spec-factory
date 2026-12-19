"""엑셀 교환 도메인 규칙 (T-17, F-16, AC-16.5, AC-16.7, BR-26, BR-27, ERD §5.2).

값 객체·순수 규칙 함수·도메인 예외만 둔다. models·표준 라이브러리만 import 한다.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from apps.core.models import BaseRecord

IMPORT_SOURCE_PREFIX = "import:"
ROW_ERROR_KEY = "__error__"
FORMULA_PREFIX = "="
ESCAPE_PREFIX = "'"


class BusinessRuleViolation(Exception):
    """업무 규칙 위반 (T-17, 아키텍처 §3). 어댑터가 422 와 br_id 로 바꾼다."""

    def __init__(self, br_id: str, message: str) -> None:
        """T-17: 위반한 BR ID 와 사용자에게 보일 사유를 담는다."""
        super().__init__(f"{br_id}: {message}")
        self.br_id = br_id
        self.message = message


class FormVersionMismatch(Exception):
    """양식 이름·버전이 다른 파일 (T-17, AC-16.5, BR-26)."""

    def __init__(self, expected: int, actual: object) -> None:
        """T-17, BR-26: 기대한 양식 버전과 파일의 값을 담는다."""
        super().__init__(f"양식 버전이 다릅니다: 기대 {expected}, 파일 {actual}")
        self.expected = expected
        self.actual = actual


class RestoreFailed(Exception):
    """백업으로 되돌리지 못했고 지금 데이터는 그대로다 (T-21, API-C05, AC-15.7)."""


@dataclass(frozen=True)
class Column:
    """엑셀 열 하나: 머리글과 모델 필드 이름 (T-17, F-16).

    외래 키의 사람이 읽는 키, 선택지 표시 이름, 파생 값처럼 필드 값 그대로가 아닌 열은
    to_cell(행 → 엑셀 값)과 from_cell(엑셀 값 → write 가 받을 값)을 준다.
    from_cell 은 읽을 수 없는 값에 ValueError 를 낸다.
    """

    header: str
    field: str
    to_cell: Callable[[Any], object] | None = None
    from_cell: Callable[[object], object] | None = None

    def read(self, record: BaseRecord) -> object:
        """행에서 엑셀에 쓸 값을 꺼낸다 (T-17, AC-16.1)."""
        return self.to_cell(record) if self.to_cell else getattr(record, self.field)

    def holds(self, record: BaseRecord, value: object) -> bool:
        """파일에서 읽은 값이 행의 지금 값과 같은가 (T-17, AC-16.1)."""
        current = self.read(record)
        return (self.from_cell(current) if self.from_cell else current) == value


@dataclass(frozen=True)
class ExcelForm:
    """업무 앱의 엑셀 양식 정의 (T-17, F-16, ERD §5.2). write 는 화면과 같은 쓰기 함수."""

    name: str
    title: str
    version: int
    model: type[BaseRecord]
    columns: tuple[Column, ...]
    write: Callable[[BaseRecord, dict[str, Any]], None]


@dataclass(frozen=True)
class SheetRow:
    """가져온 파일의 데이터 행 하나 (T-17, AC-16.2~16.4). values 키는 모델 필드 이름."""

    row_number: int
    record_id: uuid.UUID | None
    row_version: int | None
    values: dict[str, Any]


@dataclass(frozen=True)
class SheetData:
    """가져온 파일 전체 (T-17, AC-16.5): 양식 정보와 데이터 행."""

    form_name: str
    form_version: int
    source_pc: str
    rows: tuple[SheetRow, ...]


def escape_formula(value: object) -> object:
    """= 로 시작하는 문자열을 '= 문자열로 바꾼다 (T-17, BR-27, NFR-07)."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIX):
        return ESCAPE_PREFIX + value
    return value


def unescape_formula(value: object) -> object:
    """escape_formula 로 붙인 앞 ' 를 뗀다 (T-17, BR-27)."""
    if isinstance(value, str) and value.startswith(ESCAPE_PREFIX + FORMULA_PREFIX):
        return value[len(ESCAPE_PREFIX) :]
    return value


def export_filename(form: ExcelForm, today: date) -> str:
    """내보내기 파일명 화면명_v양식버전_날짜.xlsx (T-17, AC-16.7, ERD §5.2)."""
    return f"{form.title}_v{form.version}_{today:%Y%m%d}.xlsx"
