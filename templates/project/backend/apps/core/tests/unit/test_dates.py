"""행마다 다른 날 수를 더하는 날짜 계산."""

from datetime import date

from django.db.models import Value
from django.test import TestCase

from apps.core.dates import add_days
from apps.core.models import Backup


class AddDaysTests(TestCase):
    """SQLite 에서 계산한 값과 비교가 맞는지 본다."""

    def _row(self) -> Backup:
        return Backup.objects.create(
            file_name="a", reason="manual", app_version="1", size_bytes=1, sha256="0"
        )

    def test_adds_days_over_the_month_end(self) -> None:
        self._row()
        rows = Backup.objects.annotate(day=add_days(Value(date(2028, 2, 28)), Value(2)))
        self.assertEqual(rows.get().day, date(2028, 3, 1))

    def test_compares_as_a_date(self) -> None:
        self._row()
        rows = Backup.objects.annotate(day=add_days(Value(date(2026, 1, 1)), Value(30)))
        self.assertEqual(rows.filter(day__lt=date(2026, 1, 31)).count(), 0)
        self.assertEqual(rows.filter(day__lt=date(2026, 2, 1)).count(), 1)

    def test_missing_date_stays_missing(self) -> None:
        self._row()
        rows = Backup.objects.annotate(day=add_days(Value(None), Value(30)))
        self.assertIsNone(rows.get().day)
