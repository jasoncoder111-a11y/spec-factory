"""엑셀 교환 도메인 단위 테스트 (T-17, F-16, BR-27, AC-16.4, AC-16.7).

값은 모두 지어낸 고정값이다.
"""

from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import cast

from django.test import SimpleTestCase

from apps.core.domain import (
    BusinessRuleViolation,
    Column,
    ExcelForm,
    FormVersionMismatch,
    SheetRow,
    edited_on_both_sides,
    escape_formula,
    export_filename,
    next_row_version,
    unescape_formula,
)
from apps.core.models import BaseRecord


def _form() -> ExcelForm:
    return ExcelForm(
        name="records",
        title="수강기록",
        version=1,
        model=cast("type[BaseRecord]", BaseRecord),  # 추상 모델이지만 규칙 함수만 시험한다
        columns=(Column("이름", "employee_name"),),
        write=lambda instance, values: None,
    )


class FormulaEscapeTests(SimpleTestCase):
    def test_escape_prefixes_equals_text(self) -> None:
        self.assertEqual(escape_formula("=SUM(A1:A3)"), "'=SUM(A1:A3)")

    def test_escape_keeps_other_values(self) -> None:
        for value in ("김가나", "", "a=b", 7, None):
            self.assertEqual(escape_formula(value), value)

    def test_escape_prefixes_text_that_already_starts_with_quote_equals(self) -> None:
        """B20261221084755-03, A04-02: '= 로 시작하는 값도 앞에 ' 를 붙여야 왕복에서 그대로다."""
        self.assertEqual(escape_formula("'=x"), "''=x")

    def test_unescape_removes_prefix_only_for_escaped_formula(self) -> None:
        self.assertEqual(unescape_formula("'=1+1"), "=1+1")
        for value in ("'abc", "=1+1", "abc", 7, None):
            self.assertEqual(unescape_formula(value), value)

    def test_round_trip(self) -> None:
        self.assertEqual(unescape_formula(escape_formula("=SUM(A1:A3)")), "=SUM(A1:A3)")


class NextRowVersionTests(SimpleTestCase):
    """T-21, AC-16.4: 가져온 행이 받을 row_version."""

    def test_new_row_takes_the_file_version(self) -> None:
        for file_version, expected in ((5, 5), (1, 1), (0, 1), (-3, 1), (None, 1)):
            with self.subTest(file_version=file_version):
                self.assertEqual(next_row_version(file_version, None), expected)

    def test_changed_row_is_one_above_both(self) -> None:
        current = cast("BaseRecord", SimpleNamespace(row_version=3))
        for file_version, expected in ((1, 4), (3, 4), (7, 8), (None, 4)):
            with self.subTest(file_version=file_version):
                self.assertEqual(next_row_version(file_version, current), expected)


class BothSidesEditedTests(SimpleTestCase):
    """T-21, AC-16.4: 버전이 같고 값이 다른 행이 양쪽 수정인지."""

    DB_AT = datetime(2027, 1, 4, 1, 2, 3, 123456, tzinfo=UTC)

    def edited(self, file_at: datetime | None, source: str = "manual") -> bool:
        current = cast("BaseRecord", SimpleNamespace(updated_at=self.DB_AT, updated_source=source))
        return edited_on_both_sides(SheetRow(2, None, 2, {}, file_at), current, {"import:a.xlsx"})

    def test_tolerance_boundary(self) -> None:
        for micro, expected in ((0, False), (500, False), (1000, False), (1001, True)):
            for sign in (1, -1):
                with self.subTest(micro=micro, sign=sign):
                    gap = timedelta(microseconds=micro * sign)
                    self.assertIs(self.edited(self.DB_AT + gap), expected)

    def test_missing_time_is_both_sides(self) -> None:
        self.assertIs(self.edited(None), True)

    def test_import_from_unconfirmed_pc_is_both_sides(self) -> None:
        self.assertIs(self.edited(None, "import:b.xlsx"), True)

    def test_row_received_from_same_pc_is_not_both_sides(self) -> None:
        for file_at in (None, self.DB_AT - timedelta(days=1)):
            with self.subTest(file_at=file_at):
                self.assertIs(self.edited(file_at, "import:a.xlsx"), False)


class FilenameTests(SimpleTestCase):
    def test_export_filename_format(self) -> None:
        self.assertEqual(export_filename(_form(), date(2027, 1, 4)), "수강기록_v1_20270104.xlsx")


class ErrorTests(SimpleTestCase):
    def test_business_rule_violation_has_br_id_and_message(self) -> None:
        error = BusinessRuleViolation("BR-02", "종료일이 빠릅니다.")
        self.assertIsInstance(error, Exception)
        self.assertEqual((error.br_id, error.message), ("BR-02", "종료일이 빠릅니다."))

    def test_form_version_mismatch_keeps_expected_and_actual(self) -> None:
        error = FormVersionMismatch(1, 2)
        self.assertEqual((error.expected, error.actual), (1, 2))

    def test_column_is_frozen(self) -> None:
        with self.assertRaises(FrozenInstanceError):
            Column("이름", "employee_name").header = "x"  # type: ignore[misc]
