"""규칙의 뜻을 몰라도 쓸 수 있는 시험 찍기 (T-35). 교육 과정 명세로 시험한다."""

from __future__ import annotations

import ast
import json
import re

import pytest

from sf.production.app_files import render_app
from sf.production.rule_tests import RULE_TESTS
from sf.production.slot_text import owes
from tests.test_t35_app_generator import MESSAGES, _erd, _spec

ACTION = "수강생이 있는 과정은 마감으로 바꿀 수 없다"


def _files(rule: str = ACTION, spec: str | None = None) -> dict[str, str]:
    return render_app("courses", _erd(), spec or _spec(), MESSAGES.replace(ACTION, rule))


def _tests(source: str) -> list[str]:
    return re.findall(r"^def (test_\w+)", source, re.MULTILINE)


@pytest.mark.parametrize(
    "rule",
    ["같은 강사의 과정은 하루에 하나만 둔다", "시작일은 오늘보다 늦을 수 없다"],
)
def test_a_state_rule_is_judged_like_a_new_row(rule: str) -> None:
    """등록하면 막히는 값은 옮기기·되살리기로도 만들 수 없다."""
    assert _tests(_files(rule)[RULE_TESTS]) == ["test_br03_course_edits_are_judged_like_new_rows"]


@pytest.mark.parametrize(
    "rule",
    [
        ACTION,
        "휴직한 강사의 과정은 새로 등록할 수 없다",
        "과정을 정할 때 휴직한 강사는 고를 수 없다",
    ],
)
def test_an_action_rule_only_lets_other_edits_through(rule: str) -> None:
    """등록만 막는지 옮기기도 막는지는 명세를 쓴 사람만 안다. 공장이 정하지 않는다."""
    names = _tests(_files(rule)[RULE_TESTS])
    assert names == ["test_br03_course_other_edits_are_not_refused"]


@pytest.mark.parametrize(
    "rule",
    [
        "마감한 과정의 수강 기록은 고치거나 지울 수 없다",
        "마감한 과정은 수정할 수 없다",
        "마감한 과정에는 새로 등록하거나 고칠 수 없다",
        "마감한 과정은 수정하거나 삭제 표시할 수 없다",
    ],
)
def test_a_rule_that_locks_rows_gets_no_stamped_test(rule: str) -> None:
    """잠근 행은 상관없는 글을 고쳐도 막는 것이 맞고, 새 행과 다르게 판정하는 것도 맞다."""
    assert RULE_TESTS not in _files(rule)


def test_an_exception_that_allows_edits_is_not_a_lock() -> None:
    rule = "휴직한 강사의 과정은 등록할 수 없다. 강사를 바꾸지 않는 수정은 막지 않는다"
    assert _tests(_files(rule)[RULE_TESTS]) == ["test_br03_course_other_edits_are_not_refused"]


def test_the_edited_text_is_not_one_the_rule_speaks_of() -> None:
    """규칙이 말하는 열을 고치면 막는 것이 맞을 수 있다."""
    used = re.search(r'rules\.check_course_br_03, "(\w+)"', _files()[RULE_TESTS])
    assert used is not None and used[1] == "title"
    named = _files("과정 이름을 바꿀 때 수강생이 있으면 안 된다").get(RULE_TESTS, "")
    assert '"title"' not in named


def test_the_file_is_python_and_the_slot_owns_its_test() -> None:
    files = _files()
    ast.parse(files[RULE_TESTS])
    [name] = _tests(files[RULE_TESTS])
    assert owes(files["rules.py"], "check_course_br_03", name, "")


def test_nothing_is_stamped_for_records_that_cannot_be_edited() -> None:
    swagger = json.loads(_spec())
    for operations in swagger["paths"].values():
        operations.pop("patch", None)
    assert RULE_TESTS not in _files(spec=json.dumps(swagger))
