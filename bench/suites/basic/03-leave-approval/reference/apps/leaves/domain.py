"""휴가 순수 규칙 — 참고 구현."""

from datetime import date, timedelta

TRANSITIONS = {
    ("approve", "PENDING"): "APPROVED",
    ("reject", "PENDING"): "REJECTED",
    ("cancel", "PENDING"): "CANCELLED",
    ("cancel", "APPROVED"): "CANCELLED",
}


def weekdays(start: date, end: date) -> int:
    count, day = 0, start
    while day <= end:
        count += day.weekday() < 5
        day += timedelta(days=1)
    return count


def next_status(action: str, current: str) -> str | None:
    return TRANSITIONS.get((action, current))
