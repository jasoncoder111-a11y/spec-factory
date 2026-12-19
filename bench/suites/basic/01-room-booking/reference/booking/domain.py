"""회의실 예약 도메인 규칙 — 참고 구현 (정답 테스트 검증용, 에이전트에게 주지 않음)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

OPEN = time(9, 0)
CLOSE = time(18, 0)
MAX_LENGTH = timedelta(hours=4)
MAX_AHEAD_DAYS = 14


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime


class BookingError(Exception):
    def __init__(self, rule: str) -> None:
        super().__init__(rule)
        self.rule = rule


def _on_half_hour(value: datetime) -> bool:
    return value.minute in (0, 30) and value.second == 0 and value.microsecond == 0


def _rule_violated(slot: Slot) -> str | None:
    if slot.start >= slot.end:
        return "BR-01"
    if not (_on_half_hour(slot.start) and _on_half_hour(slot.end)):
        return "BR-02"
    same_day = slot.start.date() == slot.end.date()
    if not same_day or slot.start.time() < OPEN or slot.end.time() > CLOSE:
        return "BR-03"
    if slot.end - slot.start > MAX_LENGTH:
        return "BR-04"
    if slot.start.weekday() >= 5:
        return "BR-05"
    return None


def validate_slot(slot: Slot) -> None:
    rule = _rule_violated(slot)
    if rule is not None:
        raise BookingError(rule)


def overlaps(a: Slot, b: Slot) -> bool:
    return a.start < b.end and b.start < a.end


def check_booking(slot: Slot, existing: Iterable[Slot], now: datetime) -> None:
    validate_slot(slot)
    if slot.start <= now:
        raise BookingError("BR-06")
    if (slot.start.date() - now.date()).days > MAX_AHEAD_DAYS:
        raise BookingError("BR-07")
    if any(overlaps(slot, other) for other in existing):
        raise BookingError("BR-08")


def free_slots(day: date, existing: Iterable[Slot]) -> list[Slot]:
    if day.weekday() >= 5:
        return []
    opening, closing = datetime.combine(day, OPEN), datetime.combine(day, CLOSE)
    busy = sorted(
        (max(s.start, opening), min(s.end, closing))
        for s in existing
        if s.start < closing and s.end > opening
    )
    result, cursor = [], opening
    for start, end in busy:
        if start > cursor:
            result.append(Slot(cursor, start))
        cursor = max(cursor, end)
    if cursor < closing:
        result.append(Slot(cursor, closing))
    return result
