"""찍은 엑셀 양식이 쓰는 열과 행 쓰기. 값은 모두 지어낸 것이다."""

import uuid
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

from django.test import SimpleTestCase
from rest_framework import serializers

from apps.core.domain import BusinessRuleViolation
from apps.core.excel.columns import Reference, choice, clock, number, refuse, text, writer, yes_no
from apps.core.models import BaseRecord


class ItemSerializer(serializers.Serializer):
    row_version = serializers.IntegerField()
    name = serializers.CharField(max_length=5)
    size = serializers.IntegerField(max_value=9)


def _target(found: object) -> type[BaseRecord]:
    model = MagicMock()
    model._default_manager.filter.return_value.first.return_value = found
    return cast(type[BaseRecord], model)


class ColumnTests(SimpleTestCase):
    def _read(self, column: Any, cell: object) -> object:
        return column.from_cell(cell)

    def test_text_is_trimmed_and_uses_lf(self) -> None:
        self.assertEqual(self._read(text("이름", "name"), " 가\r\n나 "), "가\n나")
        self.assertEqual(self._read(text("이름", "name"), None), "")

    def test_number_never_drops_a_fraction(self) -> None:
        size = number("크기", "size")
        self.assertEqual([self._read(size, v) for v in (3, 3.0, " 3 ", None)], [3, 3, 3, None])
        for wrong in (3.5, "셋", True, "inf", "nan"):
            with self.subTest(wrong), self.assertRaises(ValueError):
                self._read(size, wrong)

    def test_clock_reads_time_cells_and_typed_times(self) -> None:
        at = clock("시각", "at")
        for cell in (time(9, 30), "9:30", " 09:30 ", "09:30:00"):
            with self.subTest(cell):
                self.assertEqual(self._read(at, cell), time(9, 30))
        self.assertEqual([self._read(at, None), self._read(at, " ")], [None, None])
        self.assertTrue(at.holds(cast(BaseRecord, SimpleNamespace(at=time(9, 30))), time(9, 30)))
        for wrong in ("24:00", "아홉 시", 9, 0.5, True, datetime(2026, 1, 1, 9), timedelta(1)):
            with self.subTest(wrong), self.assertRaisesMessage(ValueError, "시각"):
                self._read(at, wrong)

    def test_choice_uses_labels_and_refuses_unknown_ones(self) -> None:
        state = choice("상태", "state", [("a", "켜짐"), ("b", "꺼짐")])
        self.assertEqual(state.read(cast(BaseRecord, SimpleNamespace(state="a"))), "켜짐")
        self.assertEqual(self._read(state, "꺼짐"), "b")
        for wrong in (None, "a"):
            with self.subTest(wrong), self.assertRaises(ValueError):
                self._read(state, wrong)
        self.assertIs(self._read(yes_no("삭제", "is_deleted"), "예"), True)


class ReferenceTests(SimpleTestCase):
    def test_reads_the_readable_key_or_the_id(self) -> None:
        pk = uuid.uuid4()
        row = cast(BaseRecord, SimpleNamespace(box=SimpleNamespace(code="B1"), box_id=pk))
        self.assertEqual(Reference("상자", "box", key="code").read(row), "B1")
        self.assertEqual(Reference("상자", "box").read(row), str(pk))
        self.assertTrue(Reference("상자", "box", key="code").holds(row, "B1 "))
        empty = cast(BaseRecord, SimpleNamespace(box=None, box_id=None))
        self.assertEqual(Reference("상자", "box", key="code").read(empty), "")

    def test_only_a_deleted_row_may_point_to_a_deleted_row(self) -> None:
        gone = SimpleNamespace(is_deleted=True)
        column = Reference("상자", "box", target=_target(gone), key="code")
        self.assertIs(column.find("B1", deleted_too=True), gone)
        with self.assertRaisesMessage(BusinessRuleViolation, "상자"):
            column.find("B1", deleted_too=False)

    def test_blank_is_allowed_only_when_optional(self) -> None:
        column = Reference("상자", "box", target=_target(None), key="code", required=False)
        self.assertIsNone(column.find(None, deleted_too=False))
        with self.assertRaises(BusinessRuleViolation):
            Reference("상자", "box", target=_target(None), key="code").find("", deleted_too=False)


class WriterTests(SimpleTestCase):
    def setUp(self) -> None:
        self.create, self.update = MagicMock(), MagicMock()
        columns = (text("이름", "name"), number("크기", "size"))
        self.write = writer(columns, ItemSerializer, self.create, self.update)

    def _row(self, adding: bool) -> Any:
        """모델 대신 쓰는 행. 저장된 행은 이름 '가', 크기 1 이다."""
        stored = SimpleNamespace(name="가", size=1)

        class Row:
            _default_manager = MagicMock()
            _state = SimpleNamespace(adding=adding)
            id = pk = "1"
            updated_source = "import:x"

        Row._default_manager.get.return_value = stored
        return Row()

    def test_a_new_row_goes_through_create(self) -> None:
        self.write(self._row(True), {"name": "나", "size": 2})
        self.create.assert_called_once_with(name="나", size=2, id="1", updated_source="import:x")

    def test_only_changed_values_are_updated(self) -> None:
        self.write(self._row(False), {"name": "가", "size": 2})
        self.assertEqual(self.update.call_args.kwargs, {"size": 2, "updated_source": "import:x"})
        self.update.reset_mock()
        self.write(self._row(False), {"name": "가", "size": 1})
        self.update.assert_not_called()

    def test_input_checks_name_the_excel_header(self) -> None:
        with self.assertRaisesMessage(BusinessRuleViolation, "크기"):
            self.write(self._row(True), {"name": "나", "size": 10})
        self.create.assert_not_called()

    def test_an_export_only_form_refuses_every_row(self) -> None:
        with self.assertRaisesMessage(BusinessRuleViolation, "내보내기만"):
            refuse(self._row(True), {})
