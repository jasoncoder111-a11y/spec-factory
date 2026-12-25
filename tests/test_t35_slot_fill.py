"""규칙 빈칸을 로컬 모델이 채우는 과정 (시제품). 모델과 채점은 가짜로 바꿔 시험한다."""

import ast
from collections.abc import Sequence
from dataclasses import replace

import pytest

from sf.production.blueprint import Derived, Entity, Listing
from sf.production.ports import ChatMessage, ChatReply, ModelServerDown
from sf.production.scaffold import render_rules
from sf.production.slot_fill import MAX_TRIES, SYSTEM, CheckReport, NotReady, fill_slots
from sf.production.slot_text import (
    answer_body,
    carry_over,
    empty_slots,
    owes,
    slot_view,
    with_stubs,
)

RULES = '''"""업무 규칙 빈칸."""

from datetime import date
from typing import Any

from django.db.models import IntegerField, Q, QuerySet, Value

from apps.a.models import Item


def check_item_br_02(item: Item, changes: dict[str, Any]) -> None:
    """BR-02: 규칙."""
    raise NotImplementedError("BR-02")


def item_rows(today: date) -> QuerySet[Item]:
    """품목 전체.

    is_late: 늦었는가
    목록에 보일 순서대로 order_by 도 한다.
    """
    raise NotImplementedError("item_rows")


def item_state_condition(value: str, today: date) -> Q:
    """목록 조건."""
    raise NotImplementedError("state")
'''
GOOD = "```python\ndef check_item_br_02(item, changes):\n    return None\n```"


class FakeModel:
    """정해 둔 답을 차례로 돌려주고 받은 질문을 모은다."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []

    def chat(self, messages: Sequence[ChatMessage], max_tokens: int) -> ChatReply:
        self.asked.append(messages[-1].content)
        if not self.answers:
            raise ModelServerDown("끝")
        return ChatReply(self.answers.pop(0), "", "fake")


class FakeWorkspace:
    """'return None' 이 들어가면 통과로 본다."""

    def __init__(self, text: str = RULES) -> None:
        self.text = text
        self.saved: list[str] = []

    def models(self) -> str:
        return "class Item: ..."

    def rules(self) -> str:
        return self.text

    def save(self, text: str) -> None:
        self.text = text
        self.saved.append(text)

    def check(self, text: str) -> CheckReport:
        ast.parse(text)
        bad = "WRONG" in text
        failures = {"test_br02_x": "E 틀림", "test_br09_y": "E 남의 몫"} if bad else {}
        return CheckReport("pytest", "", {**failures, "test_br09_y": "E 남의 몫"})

    def test_source(self, name: str) -> str:
        return f"def {name}(): ..."


def test_empty_slots_are_found_in_dependency_order() -> None:
    assert empty_slots(RULES) == ["item_rows", "item_state_condition", "check_item_br_02"]


def test_view_shows_only_the_asked_function() -> None:
    view = slot_view(RULES, "check_item_br_02")
    assert "from apps.a.models import Item" in view and "BR-02: 규칙." in view
    assert "item_rows" not in view and "NotImplementedError" not in view


def test_stubs_replace_only_the_empty_slots() -> None:
    text = with_stubs(RULES.replace('raise NotImplementedError("BR-02")', "print(changes)"))
    assert "print(changes)" in text and "NotImplementedError" not in text
    assert "is_late=Value(0, output_field=IntegerField())" in text
    ast.parse(text)


@pytest.mark.parametrize(
    "answer",
    [
        GOOD,
        "```python\nreturn None\n```",
        "```python\nfrom typing import Any\n\n    return None\n```",
        "설명입니다.\n```python\nfrom typing import Any\n\ndef check_item_br_02(item, changes):\n"
        '    """설명."""\n    return None\n```',
    ],
)
def test_answers_with_or_without_the_signature_are_read(answer: str) -> None:
    assert answer_body(answer, RULES, "check_item_br_02").strip() == "return None"


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "```python\ndef other():\n    return 1\n```",
        "```python\ndef check_item_br_02(item, changes):\n    import os\n```",
        '```python\ndef check_item_br_02(item, changes):\n    open("x")\n```',
        "```python\ndef check_item_br_02(item, changes):\n    item.__class__.__mro__\n```",
        "```python\nif\n```",
    ],
)
def test_unusable_answers_are_refused_with_a_reason(answer: str) -> None:
    with pytest.raises(ValueError, match=r".+"):
        answer_body(answer, RULES, "check_item_br_02")


def test_reading_a_plain_attribute_by_name_is_allowed() -> None:
    answer = '```python\nreturn getattr(item, "_state", None)\n```'
    assert "getattr" in answer_body(answer, RULES, "check_item_br_02")


@pytest.mark.parametrize(
    "call", ['getattr(item, "__class__")', "getattr(item, changes)", "getattr"]
)
def test_reading_hidden_or_computed_attributes_is_refused(call: str) -> None:
    with pytest.raises(ValueError, match="getattr"):
        answer_body(f"```python\nreturn {call}\n```", RULES, "check_item_br_02")


def test_the_result_tells_why_each_try_failed() -> None:
    model = FakeModel("```python\nimport os\ndef other(): ...\n```", GOOD)
    result = fill_slots(FakeWorkspace(), model, only=["check_item_br_02"])[0]
    assert "check_item_br_02 함수가 답에 없다" in result.reasons[0]


def test_a_right_answer_is_saved() -> None:
    work = FakeWorkspace()
    results = fill_slots(work, FakeModel(GOOD), only=["check_item_br_02"])
    assert [(r.name, r.passed, r.tries) for r in results] == [("check_item_br_02", True, 1)]
    assert "return None" in work.text and "item_rows" in empty_slots(work.text)


def test_the_retry_sees_the_failure_and_the_failed_test() -> None:
    model = FakeModel(GOOD.replace("return None", 'return "WRONG"'), GOOD)
    results = fill_slots(FakeWorkspace(), model, only=["check_item_br_02"])
    assert results[0].passed and results[0].tries == 2
    assert "WRONG" in model.asked[1] and "def test_br02_x" in model.asked[1]
    assert "남의 몫" not in model.asked[1]


def test_a_slot_that_keeps_failing_stays_empty() -> None:
    work = FakeWorkspace()
    model = FakeModel(*[GOOD.replace("return None", 'return "WRONG"')] * MAX_TRIES)
    results = fill_slots(work, model, only=["check_item_br_02"])
    assert not results[0].passed and work.text == RULES


def test_a_dead_server_leaves_the_file_as_it_was() -> None:
    work = FakeWorkspace()
    with pytest.raises(ModelServerDown):
        fill_slots(work, FakeModel(), only=["check_item_br_02"])
    assert work.text == RULES


def test_failures_belong_to_the_slot_they_name() -> None:
    assert owes(RULES, "check_item_br_02", "test_br02_x", "")
    assert not owes(RULES, "check_item_br_02", "test_br03_x", "is_late")
    assert owes(RULES, "item_rows", "test_any", 'assert row["is_late"]')
    assert owes(RULES, "item_rows", "test_items_sorted_by_date", "")
    assert not owes(RULES, "item_rows", "test_others_sorted_by_date", "")


def test_filled_bodies_move_to_a_newly_stamped_file() -> None:
    old = RULES.replace('raise NotImplementedError("BR-02")', "return None")
    new = RULES.replace("BR-02: 규칙.", "BR-02: 새 설명.")
    moved = carry_over(old, new)
    assert "새 설명" in moved and "check_item_br_02" not in empty_slots(moved)
    assert "item_rows" in empty_slots(moved)


def test_the_model_is_told_that_foreign_keys_are_objects() -> None:
    assert "외래 키 값은 번호가 아니라 모델 객체" in SYSTEM


ONE_VALUE = '''from datetime import date

from apps.a.models import Item


def item_is_late(rows: QuerySet[Item], today: date) -> QuerySet[Item]:
    """rows 에 is_late 를 붙인다.

    is_late: 늦었는가
    """
    raise NotImplementedError("item_is_late")
'''


def test_a_single_value_slot_is_stubbed_on_the_given_rows() -> None:
    text = with_stubs(ONE_VALUE)
    assert "return rows.annotate(is_late=Value(0, output_field=IntegerField()))" in text
    assert owes(ONE_VALUE, "item_is_late", "test_any", 'assert row["is_late"]')


def test_a_project_that_is_already_broken_is_not_blamed_on_the_model() -> None:
    class Broken(FakeWorkspace):
        def check(self, text: str) -> CheckReport:
            return CheckReport("mypy", "apps.core.dates 없음")

    model = FakeModel(GOOD)
    with pytest.raises(NotReady, match=r"apps\.core\.dates"):
        fill_slots(Broken(), model, only=["check_item_br_02"])
    assert model.asked == []


def test_a_test_of_an_empty_rule_is_not_blamed_on_a_value_it_mentions() -> None:
    """BR-02 시험의 변수 이름이 파생 값과 같아, 맞는 답이 네 번 떨어졌다 (회의실 예약 실측)."""
    output = "refused(ask(room, 1, is_late), 'BR-02')"
    assert not owes(RULES, "item_rows", "test_br02_x", output)
    assert owes(RULES, "check_item_br_02", "test_br02_x", output)


def test_a_test_of_a_derived_or_filled_rule_still_counts_for_the_value() -> None:
    output = "assert row['is_late'] is True"
    assert owes(RULES, "item_rows", "test_br11_late", output)
    filled = RULES.replace('raise NotImplementedError("BR-02")', "return None")
    assert owes(filled, "item_rows", "test_br02_x", output)


def test_a_list_without_derived_values_is_only_sorted() -> None:
    """붙일 값이 없는데 붙이라고 시키면 모델이 쓰지 않는 값을 지어낸다 (정비 점검표 실측)."""
    entity = Entity(
        name="part",
        plural="parts",
        model="Part",
        table="a_part",
        label="부품",
        columns=(),
        models={"a_part": "Part"},
        create_api="",
        create=(),
        update_api="",
        listing=Listing(),
        derived=(),
        related=(),
        rules=(),
        ent="ENT-01",
        refs="",
        schema="Part",
        order="목록은 순서가 작은 것부터 보인다.",
    )
    text = " ".join(render_rules("a", [entity]).split())
    assert "목록은 순서가 작은 것부터 보인다." in text
    assert "annotate 는 쓰지 않는다" in text and "order_by" in text
    assert "파생 값을 annotate 로 붙인다" not in text and "add_days(날짜 식" not in text
    valued = replace(entity, derived=(Derived("is_old", "오래됨"),))
    assert "파생 값을 annotate 로 붙인다" in render_rules("a", [valued])
