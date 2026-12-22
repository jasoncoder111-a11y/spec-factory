"""엑셀 가져오기·내보내기 보완의 core 동작 테스트 (B20261221084755-03, FR-07, BR-27).

DB 없이 내보내기 → 읽기 왕복만 본다. 값은 모두 지어낸 고정값이다.
"""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

from django.test import SimpleTestCase

from apps.core.domain import Column, ExcelForm, PcIdentity, escape_formula, unescape_formula
from apps.core.excel.workbook import read_import, write_export
from apps.core.models import BaseRecord

NOW = datetime(2027, 1, 15, 9, 0, tzinfo=UTC)
TRICKY = ["'=주의", "'=1+1", "=1+1", "'", "'x", "''=a", "평범한 메모"]


def _text(cell: object) -> str:
    return "" if cell is None else str(cell)


def _form() -> ExcelForm:
    return ExcelForm(
        name="memos",
        title="메모",
        version=1,
        model=cast("type[BaseRecord]", BaseRecord),  # 열마다 from_cell 이 있어 모델 필드는 안 본다
        columns=(Column("메모", "note", from_cell=_text),),
        write=lambda instance, values: None,
    )


def _record(number: int, note: str) -> Any:
    return SimpleNamespace(id=uuid.UUID(int=number), row_version=1, updated_at=NOW, note=note)


class FormulaRoundTripTests(SimpleTestCase):
    """B20261221084755-03 A04-02: 앞에 '= 가 붙은 글자도 왕복에서 그대로다."""

    def test_unescape_of_escape_returns_the_same_text(self) -> None:
        """B20261221084755-03, A04-02, BR-27: escape 한 값을 unescape 하면 원래 값이 된다."""
        for value in TRICKY:
            with self.subTest(value=value):
                self.assertEqual(unescape_formula(escape_formula(value)), value)

    def test_write_export_then_read_import_keeps_every_note(self) -> None:
        """B20261221084755-03, A04-02, FR-07, BR-27: 내보낸 값을 다시 읽으면 값이 같다."""
        form = _form()
        records = [_record(number, note) for number, note in enumerate(TRICKY, start=1)]
        # G2-01 K-07: 내보낸 PC 는 컴퓨터 이름 글자가 아니라 설치 ID 와 이름의 쌍이다.
        pc = PcIdentity("00000000-0000-4000-8000-0000000000a1", "PC-A")
        sheet = read_import(write_export(form, records, pc, NOW), form)
        self.assertEqual([row.values["note"] for row in sheet.rows], TRICKY)
