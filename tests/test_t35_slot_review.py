"""채운 규칙 검토표: 새 값을 보지 않는 답을 찾고, 규칙 문장과 답을 나란히 적는다 (T-35)."""

from __future__ import annotations

import pytest

from sf.production.slot_review import render_review, review_slots

MODELS = """
class Inspection(BaseRecord):
    facility = models.ForeignKey(Facility, on_delete=models.PROTECT)
    inspected_on = models.DateField()
    result = models.CharField(max_length=10)

class Action(BaseRecord):
    inspection = models.ForeignKey(Inspection, on_delete=models.PROTECT)
    done_on = models.DateField(null=True)
"""
HEAD = "def check_action_br_07(action: Action, changes: dict[str, Any]) -> None:\n"
DOC = '''    """BR-07: 조치 완료일은 그 점검의 점검일보다 이를 수
    없다

    조치를 등록·수정하기 직전에 부른다.
    """
'''


def _rules(*body: str) -> str:
    return HEAD + DOC + "".join(f"    {line}\n" for line in body)


def _stale(*body: str) -> tuple[str, ...]:
    return review_slots(_rules(*body), MODELS)[0].stale


NEW_DATE = 'done = changes.get("done_on", action.done_on)'


def test_the_real_mistake_is_found() -> None:
    """처음부터 찍은 3회 가운데 두 번 나온 답: 옮겨 갈 점검이 아니라 옛 점검의 날짜와 견준다."""
    assert _stale(
        NEW_DATE, "if done and done < action.inspection.inspected_on:", "    raise X"
    ) == ("action.inspection.inspected_on",)


@pytest.mark.parametrize(
    "read",
    [
        'changes.get("inspection", action.inspection).inspected_on',
        '(changes["inspection"] if "inspection" in changes else action.inspection).inspected_on',
        '(changes.get("inspection") or action.inspection).inspected_on',
        'changes.get("inspection_id", action.inspection_id)',
    ],
)
def test_reading_the_new_value_is_fine(read: str) -> None:
    assert _stale(NEW_DATE, f"day = {read}") == ()


def test_preferring_the_old_value_is_found() -> None:
    """changes 를 찾기는 하지만 옛 값이 있으면 그것을 쓴다 (첫 답 16개를 모은 실측에서 나옴)."""
    old_first = "action.inspection or changes.get('inspection')"
    assert _stale(NEW_DATE, f"seen = {old_first}") == (old_first,)
    assert _stale("both = action.done_on or changes.get('inspection')", NEW_DATE) == ()


def test_comparing_old_and_new_of_the_same_field_is_fine() -> None:
    """BR-08 처럼 '바꿀 수 없다'는 규칙은 옛 값도 봐야 한다."""
    assert _stale(NEW_DATE, "if done == action.done_on:", "    return") == ()


def test_names_that_are_not_columns_are_fine() -> None:
    assert _stale("if action._state.adding or action.pk is None:", "    return") == ()


def test_getattr_and_a_plain_column_are_seen_too() -> None:
    assert _stale('day = getattr(action, "done_on")') == ("getattr(action, 'done_on')",)
    assert _stale("day = action.done_on", "same = action.done_on") == ("action.done_on",)


def test_a_check_for_new_rows_only_is_noted_and_not_blamed() -> None:
    """등록이면 둘 다 새 값이다. 대신 수정 때 검사하지 않는다고 알린다."""
    note = review_slots(
        _rules("if not action._state.adding:", "    return", "day = action.done_on"), MODELS
    )[0]
    assert (note.stale, note.create_only) == ((), True)


def test_reads_before_the_new_rows_only_guard_still_count() -> None:
    lines = ("day = action.done_on", "if not action._state.adding:", "    return")
    assert _stale(*lines) == ("action.done_on",)


def test_empty_slots_and_helpers_are_left_out() -> None:
    helper = "def by_hand() -> None:\n    return None\n"
    assert review_slots(_rules("raise NotImplementedError") + helper, MODELS) == ()


def test_row_slots_are_listed_without_a_verdict() -> None:
    rules = (
        "def action_rows(today: date) -> QuerySet[Action]:\n"
        '    """조치 전체.\n\n    is_late: 늦은 조치인가\n    """\n'
        "    return Action.objects.all()\n"
    )
    note = review_slots(rules, MODELS)[0]
    assert (note.name, note.stale, note.create_only) == ("action_rows", (), False)


def test_the_sheet_puts_suspects_first_and_shows_rule_beside_answer() -> None:
    fine = _rules(NEW_DATE).replace("br_07", "br_01").replace("BR-07", "BR-01")
    text = render_review(review_slots(fine + "\n\n" + _rules("day = action.done_on"), MODELS))
    assert text.index("BR-07") < text.index("BR-01")
    assert "[주의]" in text and "`action.done_on`" in text
    assert "조치 완료일은 그 점검의 점검일보다 이를 수\n> 없다" in text
    assert "day = action.done_on" in text
