"""엑셀에 담을 수 없는 제어 문자의 내보내기·왕복 (T-17, F-16, API-C09, AC-16.1).

메모에 세로 탭(U+000B, 파워포인트의 줄바꿈) 같은 글자가 하나만 있어도 그 자원의 내보내기가
500 으로 끝났다. 엑셀의 표기 _xHHHH_ 로 적고 읽을 때 되돌린다.
"""

import io

import pytest
from openpyxl import Workbook, load_workbook

from apps.core.domain import escape_control, unescape_control
from apps.core.excel.workbook import _cell_value, _raw

TEXTS = [
    "가\x0b나",
    "\x00\x01\x08\x0c\x0e\x1f\ufffe\uffff",
    "줄\n바꿈\t탭",
    "_x000B_",
    "_x005F_x000B_",
    "_x_x000B_",
    "_xD800_",
    "a_x12_b",
    "=1+1\x0b",
    "'\x0b=",
    "\x0b=1",
    "평범한 글자",
    "",
]


@pytest.mark.parametrize("text", TEXTS)
def test_text_survives_a_real_xlsx_round_trip(text: str) -> None:
    """T-17, AC-16.1: 파일로 저장했다 읽으면 원래 글자와 같다 (빈 글자는 빈 칸)."""
    book = Workbook()
    book.worksheets[0]["A1"] = str(_cell_value(text))
    out = io.BytesIO()
    book.save(out)
    cell = load_workbook(io.BytesIO(out.getvalue())).worksheets[0]["A1"]
    assert (_raw(cell) or "") == text


def test_escape_uses_the_excel_notation() -> None:
    """T-17: 담을 수 없는 글자만 _xHHHH_ 로, 원래 그렇게 생긴 글자는 밑줄을 표기로 바꾼다."""
    assert escape_control("가\x0b나") == "가_x000B_나"
    assert escape_control("_x000B_") == "_x005F_x000B_"
    assert escape_control("줄\n바꿈\t탭") == "줄\n바꿈\t탭"
    assert escape_control(3) == 3 and escape_control(None) is None


def test_unescape_reads_what_excel_saves() -> None:
    """T-17: 엑셀이 다시 저장한 소문자 표기도 읽고, 표기가 아닌 글자와 글자 아닌 값은 그대로다."""
    assert unescape_control("가_x000b_나") == "가\x0b나"
    assert unescape_control("_x12_") == "_x12_"
    assert unescape_control("_xD800_") == "_xD800_"
    assert unescape_control(3) == 3
