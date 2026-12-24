"""조회 안에서 하는 날짜 계산."""

from typing import Any

from django.db.models import DateField, Func


class _AddDays(Func):
    """SQLite 의 DATE(날짜, 'N days'). 날짜가 비어 있으면 결과도 비어 있다."""

    template = "DATE(%(expressions)s || ' days')"
    arity = 2


def add_days(day: Any, days: Any) -> Func:
    """날짜 식에 날 수 식을 더한 날짜 식. 행마다 날 수가 달라도 된다."""
    return _AddDays(day, days, output_field=DateField())
