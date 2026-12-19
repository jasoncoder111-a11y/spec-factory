"""정답 테스트: 회의실 예약 규칙 (task.md BR-01~BR-08). 에이전트에게 보이지 않는다."""

from datetime import date, datetime

import pytest

from booking.domain import BookingError, Slot, check_booking, free_slots, overlaps, validate_slot

WED = date(2027, 3, 3)
SAT = date(2027, 3, 6)
NOW = datetime(2027, 3, 1, 8, 0)  # 월요일 08:00


def at(day: date, hour: int, minute: int = 0, second: int = 0, micro: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, second, micro)


def slot(day: date, start: tuple[int, int], end: tuple[int, int]) -> Slot:
    return Slot(at(day, *start), at(day, *end))


def rule_of(func, *args) -> str:
    with pytest.raises(BookingError) as info:
        func(*args)
    return info.value.rule


def test_booking_error_carries_rule_and_is_exception():
    error = BookingError("BR-05")
    assert isinstance(error, Exception)
    assert error.rule == "BR-05"


def test_slot_is_frozen_value():
    a = slot(WED, (10, 0), (11, 0))
    assert a == slot(WED, (10, 0), (11, 0))
    with pytest.raises(AttributeError):
        a.start = at(WED, 9)  # type: ignore[misc]


@pytest.mark.parametrize(
    ("value", "rule"),
    [
        (slot(WED, (10, 0), (10, 0)), "BR-01"),
        (slot(WED, (10, 15), (11, 0)), "BR-02"),
        (slot(WED, (10, 0), (11, 45)), "BR-02"),
        (Slot(at(WED, 10, 0, 1), at(WED, 11)), "BR-02"),
        (Slot(at(WED, 10), at(WED, 11, 0, 0, 5)), "BR-02"),
        (slot(WED, (8, 30), (10, 0)), "BR-03"),
        (slot(WED, (17, 0), (18, 30)), "BR-03"),
        (Slot(at(WED, 17), at(date(2027, 3, 4), 9, 30)), "BR-03"),
        (slot(WED, (9, 0), (13, 30)), "BR-04"),
        (slot(SAT, (10, 0), (11, 0)), "BR-05"),
        (slot(date(2027, 3, 7), (10, 0), (11, 0)), "BR-05"),
    ],
)
def test_validate_slot_rules(value, rule):
    assert rule_of(validate_slot, value) == rule


def test_validate_slot_boundaries_are_allowed():
    validate_slot(slot(WED, (9, 0), (13, 0)))  # 정확히 4시간, 09:00 시작
    validate_slot(slot(WED, (17, 30), (18, 0)))  # 18:00 끝


def test_validate_slot_reports_first_rule_in_order():
    # BR-01 과 BR-02·BR-05 를 함께 어기면 BR-01
    assert rule_of(validate_slot, Slot(at(SAT, 11, 15), at(SAT, 10))) == "BR-01"
    # BR-02 와 BR-03 을 함께 어기면 BR-02
    assert rule_of(validate_slot, slot(WED, (8, 10), (9, 0))) == "BR-02"
    # BR-04 와 BR-05 를 함께 어기면 BR-04
    assert rule_of(validate_slot, slot(SAT, (9, 0), (14, 0))) == "BR-04"


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (((10, 0), (11, 0)), ((10, 30), (11, 30)), True),
        (((10, 0), (12, 0)), ((10, 30), (11, 0)), True),
        (((10, 0), (11, 0)), ((10, 0), (11, 0)), True),
        (((10, 0), (11, 0)), ((11, 0), (12, 0)), False),
        (((12, 0), (13, 0)), ((10, 0), (11, 0)), False),
    ],
)
def test_overlaps(a, b, expected):
    first, second = slot(WED, *a), slot(WED, *b)
    assert overlaps(first, second) is expected
    assert overlaps(second, first) is expected


def test_check_booking_accepts_valid_slot():
    existing = [slot(WED, (9, 0), (10, 0)), slot(WED, (11, 0), (12, 0))]
    assert check_booking(slot(WED, (10, 0), (11, 0)), existing, NOW) is None


def test_check_booking_runs_slot_rules_first():
    past_and_weekend = slot(date(2027, 2, 27), (10, 0), (11, 0))
    assert rule_of(check_booking, past_and_weekend, [], NOW) == "BR-05"


def test_check_booking_rejects_past_and_now():
    assert rule_of(check_booking, slot(WED, (10, 0), (11, 0)), [], at(WED, 12)) == "BR-06"
    assert rule_of(check_booking, slot(WED, (10, 0), (11, 0)), [], at(WED, 10)) == "BR-06"


def test_check_booking_fourteen_day_window():
    day14 = date(2027, 3, 15)  # 월요일, now 로부터 14일
    day15 = date(2027, 3, 16)
    check_booking(slot(day14, (17, 0), (18, 0)), [], NOW)
    assert rule_of(check_booking, slot(day15, (9, 0), (10, 0)), [], NOW) == "BR-07"


def test_check_booking_overlap_is_br08_and_after_window():
    existing = [slot(WED, (10, 30), (11, 30))]
    assert rule_of(check_booking, slot(WED, (10, 0), (11, 0)), existing, NOW) == "BR-08"
    far = slot(date(2027, 3, 17), (10, 0), (11, 0))
    assert rule_of(check_booking, far, [far], NOW) == "BR-07"


def test_check_booking_accepts_generator_of_existing():
    existing = (s for s in [slot(WED, (13, 0), (14, 0))])
    assert rule_of(check_booking, slot(WED, (13, 30), (14, 30)), existing, NOW) == "BR-08"


def test_free_slots_empty_day_is_whole_day():
    assert free_slots(WED, []) == [slot(WED, (9, 0), (18, 0))]


def test_free_slots_weekend_is_empty():
    assert free_slots(SAT, []) == []


def test_free_slots_unsorted_and_overlapping_existing():
    existing = [
        slot(WED, (14, 0), (15, 0)),
        slot(WED, (9, 0), (10, 0)),
        slot(WED, (10, 30), (12, 0)),
        slot(WED, (11, 0), (12, 30)),
        slot(WED, (15, 0), (16, 0)),
    ]
    assert free_slots(WED, existing) == [
        slot(WED, (10, 0), (10, 30)),
        slot(WED, (12, 30), (14, 0)),
        slot(WED, (16, 0), (18, 0)),
    ]


def test_free_slots_ignores_other_days_and_clips_to_hours():
    existing = [
        slot(date(2027, 3, 4), (9, 0), (18, 0)),
        Slot(at(WED, 7), at(WED, 9, 30)),
        Slot(at(WED, 17, 30), at(WED, 20)),
    ]
    assert free_slots(WED, existing) == [slot(WED, (9, 30), (17, 30))]


def test_free_slots_fully_booked_day():
    existing = [slot(WED, (9, 0), (13, 0)), slot(WED, (13, 0), (17, 0)), slot(WED, (17, 0), (18, 0))]
    assert free_slots(WED, existing) == []
