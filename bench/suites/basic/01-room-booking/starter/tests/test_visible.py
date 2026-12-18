from datetime import datetime

import pytest

from booking.domain import BookingError, Slot, overlaps, validate_slot


def test_valid_slot_passes():
    validate_slot(Slot(datetime(2027, 3, 3, 10, 0), datetime(2027, 3, 3, 11, 30)))


def test_end_before_start_is_br01():
    with pytest.raises(BookingError) as info:
        validate_slot(Slot(datetime(2027, 3, 3, 11, 0), datetime(2027, 3, 3, 10, 0)))
    assert info.value.rule == "BR-01"


def test_touching_slots_do_not_overlap():
    a = Slot(datetime(2027, 3, 3, 10, 0), datetime(2027, 3, 3, 11, 0))
    b = Slot(datetime(2027, 3, 3, 11, 0), datetime(2027, 3, 3, 12, 0))
    assert overlaps(a, b) is False
