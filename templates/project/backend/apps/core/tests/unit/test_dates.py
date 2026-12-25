"""행마다 다른 날 수를 더하는 날짜 계산."""

from datetime import date, time

from django.db.models import Value
from django.test import TestCase

from apps.core.dates import add_days, minutes_between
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


class MinutesBetweenTests(TestCase):
    def _minutes(self, start: time | None, end: time | None) -> int | None:
        Backup.objects.create(
            file_name="a", reason="manual", app_version="1", size_bytes=1, sha256="0"
        )
        rows = Backup.objects.annotate(minutes=minutes_between(Value(start), Value(end)))
        found: int | None = rows.get().minutes
        Backup.objects.all().delete()
        return found

    def test_every_length_of_a_day_is_exact(self) -> None:
        for minutes in (0, 1, 7, 30, 90, 599, 1439):
            with self.subTest(minutes):
                self.assertEqual(self._minutes(time(0), time(*divmod(minutes, 60))), minutes)
        self.assertEqual(self._minutes(time(9, 50), time(10, 5)), 15)
        self.assertEqual(self._minutes(time(10), time(9)), -60)

    def test_missing_time_stays_missing(self) -> None:
        self.assertIsNone(self._minutes(None, time(9)))
