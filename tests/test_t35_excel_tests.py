"""엑셀 시험 찍기 (T-35). 교육 과정 명세로 시험한다."""

from __future__ import annotations

import ast
import re

import pytest

from sf.production.app_files import render_app
from sf.production.excel_tests import EXCEL_TESTS, alphabets
from sf.production.slot_text import owes
from tests.test_t35_app_generator import MESSAGES, _erd, _spec
from tests.test_t35_excel_files import TEACHER, _course, _exporting, _with_forms

CELLS = "test_excel_cells_follow_the_spec"
SAME = "test_excel_the_same_file_changes_nothing"
WRONG = "test_excel_a_wrong_cell_refuses_only_its_row"
MOVE = "test_excel_moving_to_an_empty_pc_keeps_every_value"


def _files(*rows: str) -> dict[str, str]:
    return render_app("courses", _with_forms(*rows), _exporting(), MESSAGES)


@pytest.fixture(scope="module")
def made() -> str:
    return _files(_course(), TEACHER)[EXCEL_TESTS]


def test_the_tests_are_where_the_gate_looks(made: str) -> None:
    """검사 14 는 apps/*/tests/excel 을 찾는다."""
    assert EXCEL_TESTS.startswith("tests/excel/test_")
    ast.parse(made)
    assert re.findall(r"^def (test_\w+)", made, re.MULTILINE) == [CELLS, SAME, WRONG, MOVE]


def test_a_spec_without_importable_forms_gets_no_tests() -> None:
    assert EXCEL_TESTS not in render_app("courses", _erd(), _spec(), MESSAGES)
    export_only = _course().replace("| 예 |", "| 아니오 |")
    assert EXCEL_TESTS not in _files(export_only, TEACHER)


def test_only_importable_forms_are_tested(made: str) -> None:
    forms = made.split("FORMS: ")[1].split("\n)\n")[0]
    assert '"과정"' in forms and '"강사"' not in forms


@pytest.mark.parametrize(
    "case",
    [
        ("과정번호", "?"),
        ("과정번호", None),
        ("이름", None),
        ("강사", "없는 값"),
        ("상태", "모르는 값"),
        ("시작일", "내일"),
        ("삭제", "모르는 값"),
    ],
)
def test_each_column_gets_a_wrong_cell_that_fits_its_type(made: str, case: tuple[str, str]) -> None:
    wrong = ast.literal_eval(made.split("WRONG: ")[1].split(" = ", 1)[1].split("\n\n")[0])
    assert case in wrong["과정"]


def test_exported_cells_are_compared_with_the_spec(made: str) -> None:
    """열이 서로 바뀐 것은 내보내고 다시 가져오면 상쇄되어 보이지 않는다."""
    columns = ast.literal_eval(made.split("COLUMNS: ")[1].split(" = ", 1)[1].split("\n# ")[0])
    assert ("강사", "teacher.staff_no", {}) in columns["과정"]
    assert ("상태", "status", {"open": "모집 중", "closed": "마감"}) in columns["과정"]
    assert ("삭제", "is_deleted", {True: "예", False: "아니오"}) in columns["과정"]


def test_a_cell_that_may_be_blank_is_not_called_wrong(made: str) -> None:
    assert '("메모", None)' not in made


def test_keys_are_made_from_the_format_of_the_spec(made: str) -> None:
    assert alphabets("^ED[0-9]{2}$") == ["E", "D", "0123456789", "0123456789"]
    assert alphabets("^[A-Z]{1,3}$") == ["ABCDEFGHIJKLMNOPQRSTUVWXYZ"] * 3
    assert alphabets("^(a|b)$") is None
    assert '"course_no"' in made


def test_a_correct_rule_is_never_blamed_for_the_excel_tests() -> None:
    """규칙 빈칸의 몫은 test_brNN_ 으로만 안다."""
    rules = _files(_course(), TEACHER)["rules.py"]
    assert not owes(rules, "check_course_br_03", MOVE, "")
