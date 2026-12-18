"""엑셀 교환 도메인 단위 테스트 (T-17, F-16, BR-27, AC-16.7). 값은 모두 지어낸 고정값이다."""

from dataclasses import FrozenInstanceError
from datetime import date
from typing import cast

from django.test import SimpleTestCase

from apps.core.domain import (
    BusinessRuleViolation,
    Column,
    ExcelForm,
    FormVersionMismatch,
    escape_formula,
    export_filename,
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
        for value in ("김가나", "", "'=x", "a=b", 7, None):
            self.assertEqual(escape_formula(value), value)

    def test_unescape_removes_prefix_only_for_escaped_formula(self) -> None:
        self.assertEqual(unescape_formula("'=1+1"), "=1+1")
        for value in ("'abc", "=1+1", "abc", 7, None):
            self.assertEqual(unescape_formula(value), value)

    def test_round_trip(self) -> None:
        self.assertEqual(unescape_formula(escape_formula("=SUM(A1:A3)")), "=SUM(A1:A3)")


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
