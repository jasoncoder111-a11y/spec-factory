"""엑셀 교환 도메인 규칙 (T-17, F-16, AC-16.5, AC-16.7, BR-26, BR-27, ERD §5.2).

값 객체·순수 규칙 함수·도메인 예외만 둔다. models·표준 라이브러리만 import 한다.
"""

import re
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from apps.core.models import BaseRecord

IMPORT_SOURCE_PREFIX = "import:"
ROW_ERROR_KEY = "__error__"
FORMULA_PREFIX = "="
ESCAPE_PREFIX = "'"
# xlsx(XML 1.0)에 담을 수 없는 글자. 탭·줄바꿈은 담을 수 있다. 엑셀은 _xHHHH_ 로 적는다.
_CONTROL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
# 짝 없는 서로게이트(D800~DFFF)는 DB 에 적을 수 없어 되돌리지 않는다.
_NOTATION_RE = re.compile("_x((?![Dd][89A-Fa-f])[0-9A-Fa-f]{4})_")
_NOTATION_START_RE = re.compile("_(?=x[0-9A-Fa-f]{4}_)")
# 엑셀은 시각을 날짜 일련번호(실수)로 담는다. 왕복하면 밀리초로 반올림되어 최대 약 0.5ms
# 어긋난다(실측).
# 그 오차는 덮고, 사람이 따로 고친 두 시각이 우연히 들어올 틈은 거의 없도록 1ms 로 둔다.
UPDATED_AT_TOLERANCE = timedelta(milliseconds=1)
# 파일의 버전을 DB 에 이어받으므로 PositiveIntegerField 가 담는 값까지만 받는다.
MAX_ROW_VERSION = 2_147_483_647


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


class UnreadableFile(Exception):
    """xlsx 로 읽을 수 없거나 너무 큰 파일 (T-17, API-C06). 메시지는 사용자에게 그대로 보인다."""


class ConflictChanged(Exception):
    """충돌 화면을 본 뒤 DB 값이 바뀌어 파일 값으로 덮지 않았다 (T-17, AC-16.4)."""

    def __init__(self, row_numbers: tuple[int, ...]) -> None:
        """T-17, AC-16.4: 다시 골라야 하는 엑셀 행 번호를 담는다."""
        super().__init__("충돌 화면을 연 뒤 내 PC 값이 바뀌었습니다. 값을 확인하고 다시 고르세요.")
        self.row_numbers = row_numbers


class BackupFailed(Exception):
    """백업 파일을 만들지 못했다. 업무 데이터는 바꾸지 않았다 (T-17, BR-25)."""


class RestoreFailed(Exception):
    """백업으로 되돌리지 못했고 지금 데이터는 그대로다 (T-21, API-C05, AC-15.7)."""


class RestoreIncomplete(RestoreFailed):
    """되돌리다 실패했고 지금 데이터로도 돌아오지 못했다. 데이터가 그대로라고 알리지 않는다."""


class NoticesUnreadable(Exception):
    """오픈소스 고지 파일이 있지만 깨졌다 (G2-01, A11-01, A11-03, API-C02).

    파일이 없는 것(개발 중)과 구분한다. 메시지는 사용자에게 그대로 보인다.
    """


@dataclass(frozen=True)
class PcIdentity:
    """PC 하나: 가리는 값인 설치 고유 ID 와 보이기만 하는 컴퓨터 이름 (G2-01, K-07, AC-16.4).

    컴퓨터 이름은 PC 마다 같을 수 있어 같은 PC 판정에 쓰지 않는다.
    """

    id: str
    name: str


def as_install_id(raw: object) -> str:
    """설치 ID 로 읽는다. UUID 글자가 아니면 "" (알 수 없음) (G2-01, K-07, AC-16.4).

    이 변경 전 앱이 내보낸 파일은 _meta 의 source_pc 에 컴퓨터 이름만 있다. 그런 파일은
    어느 PC 에서 왔는지 모르는 것으로 보고, 같은 PC 에서 받은 행으로 치지 않는다(충돌로 묻는다).
    """
    try:
        return str(uuid.UUID(str(raw)))
    except ValueError:
        return ""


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
    """가져온 파일의 데이터 행 하나 (T-17, AC-16.2~16.4). values 키는 모델 필드 이름.

    updated_at 은 시간대 있는 UTC 이고, 파일에서 비었거나 읽을 수 없으면 None 이다.
    """

    row_number: int
    record_id: uuid.UUID | None
    row_version: int | None
    values: dict[str, Any]
    updated_at: datetime | None = None


@dataclass(frozen=True)
class SheetData:
    """가져온 파일 전체 (T-17, AC-16.5): 양식 정보와 데이터 행.

    G2-01 K-07: source_pc 는 내보낸 PC 의 설치 ID 이고 모르면 "" 다. source_pc_name 은
    사람이 읽을 컴퓨터 이름으로 판정에 쓰지 않는다.
    """

    form_name: str
    form_version: int
    source_pc: str
    rows: tuple[SheetRow, ...]
    source_pc_name: str = ""


@dataclass(frozen=True)
class ConflictChoices:
    """충돌 행의 선택 (T-17, AC-16.4). 키는 엑셀 행 번호이고 고르지 않은 행은 mine 이다.

    seen 은 화면에 보인 DB 의 row_version 이다. 있으면 그 뒤 바뀐 행을 파일 값으로 덮지 않는다.
    """

    picks: Mapping[int, str] = field(default_factory=dict)
    seen: Mapping[int, int] = field(default_factory=dict)

    def pick(self, row_number: int) -> str:
        """행의 선택. 기본은 내 PC 값 유지 (T-17, AC-16.4)."""
        return self.picks.get(row_number, "mine")


def edited_on_both_sides(row: SheetRow, current: BaseRecord, received: Collection[str]) -> bool:
    """버전이 같고 값이 다른 행을 양쪽에서 고친 것으로 볼지 정한다 (T-21, AC-16.4, SC-06.6).

    G2-01 K-07: PC 는 설치 ID 로 가린다(컴퓨터 이름 아님).
    두 PC 가 한 번씩 고치면 버전이 같아지므로 버전만으로는 알 수 없다. 파일과 같은 PC 에서
    받은 행과, 파일의 updated_at 이 DB 와 같은 행(이 DB 가 내보낸 상태)은 양쪽 수정이 아니다.
    received 는 파일과 같은 PC 에서만 받은 것이 확인된 updated_source 값들이다.
    """
    if current.updated_source in received:
        return False
    if row.updated_at is None:
        return True
    return abs(row.updated_at - current.updated_at) > UPDATED_AT_TOLERANCE


def next_row_version(file_version: int | None, current: BaseRecord | None) -> int:
    """가져온 행의 새 row_version (T-21, AC-16.4).

    새 행은 파일의 버전을 이어받는다. 1 로 되돌리면 같은 PC 의 옛 파일이 새 값을 덮는다.
    고친 행은 DB 와 파일 가운데 큰 값보다 1 크다. 손으로 추가해 버전이 빈 행은 1 이다.
    """
    version = file_version or 0
    if current is None:
        return max(version, 1)
    return max(version, current.row_version) + 1


def _needs_escape(text: str) -> bool:
    """앞에 ' 를 붙여야 하는 글자: 수식 문자나 ' 로 시작한다 (B20261221084755-03, A04-02)."""
    return text.startswith((FORMULA_PREFIX, ESCAPE_PREFIX))


def escape_formula(value: object) -> object:
    """수식 문자(=)나 ' 로 시작하는 문자열 앞에 ' 를 붙인다 (T-17, BR-27, NFR-07).

    B20261221084755-03 A04-02: ' 로 시작하는 글자에도 붙여야 unescape_formula 로 되돌릴 때
    원래 값과 같다. 예: '=주의 → ''=주의 → '=주의, ' → '' → '.
    """
    if isinstance(value, str) and _needs_escape(value):
        return ESCAPE_PREFIX + value
    return value


def unescape_formula(value: object) -> object:
    """escape_formula 로 붙인 앞 ' 하나를 뗀다 (T-17, BR-27).

    B20261221084755-03 A04-02: ' 뒤에 수식 문자나 ' 가 올 때만 뗀다. 'x 처럼 사람이 적은
    ' 는 escape_formula 가 붙이지 않는 모양이라 그대로 둔다.
    """
    if not isinstance(value, str) or not value.startswith(ESCAPE_PREFIX):
        return value
    rest = value[len(ESCAPE_PREFIX) :]
    return rest if _needs_escape(rest) else value


def escape_control(value: object) -> object:
    """엑셀에 담을 수 없는 글자를 엑셀 표기 _xHHHH_ 로 바꾼다 (T-17, AC-16.1).

    원래 그렇게 생긴 글자는 앞 밑줄을 _x005F_ 로 바꿔, unescape_control 로 되돌리면 같다.
    """
    if not isinstance(value, str):
        return value
    marked = _NOTATION_START_RE.sub("_x005F_", value)
    return _CONTROL_RE.sub(lambda found: f"_x{ord(found.group()):04X}_", marked)


def unescape_control(value: object) -> object:
    """엑셀 표기 _xHHHH_ 를 원래 글자로 되돌린다 (T-17, AC-16.1)."""
    if not isinstance(value, str):
        return value
    return _NOTATION_RE.sub(lambda found: chr(int(found.group(1), 16)), value)


def export_filename(form: ExcelForm, today: date) -> str:
    """내보내기 파일명 화면명_v양식버전_날짜.xlsx (T-17, AC-16.7, ERD §5.2)."""
    return f"{form.title}_v{form.version}_{today:%Y%m%d}.xlsx"
