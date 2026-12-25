"""조회 안에서 하는 날짜·시각 계산."""

from typing import Any

from django.db.models import DateField, Func, IntegerField


class _AddDays(Func):
    """SQLite 의 DATE(날짜, 'N days'). 날짜가 비어 있으면 결과도 비어 있다."""

    template = "DATE(%(expressions)s || ' days')"
    arity = 2


def add_days(day: Any, days: Any) -> Func:
    """날짜 식에 날 수 식을 더한 날짜 식. 행마다 날 수가 달라도 된다."""
    return _AddDays(day, days, output_field=DateField())


class _MinutesBetween(Func):
    """SQLite 의 JULIANDAY 차이를 분으로. 부동소수 오차는 반올림으로 없앤다."""

    template = "CAST(ROUND((JULIANDAY(%(expressions)s)) * 1440) AS INTEGER)"
    arg_joiner = ") - JULIANDAY("
    arity = 2


def minutes_between(start: Any, end: Any) -> Func:
    """시작 시각 식부터 끝 시각 식까지의 분(정수) 식. 끝이 이르면 음수, 하나라도 비면 빈 값."""
    return _MinutesBetween(end, start, output_field=IntegerField())
