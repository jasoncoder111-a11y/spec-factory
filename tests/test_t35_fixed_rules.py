"""늘 같은 모양의 규칙(기록 수 세기, 기록이 있으면 삭제 금지)은 빈칸으로 남기지 않고 찍는다."""

import ast
import json

import pytest

from sf.production.app_files import render_app, wire_contract
from tests.test_t35_app_generator import MESSAGES, _erd, _spec

COUNT = "삭제 표시 안 된 과정 수"
BLOCK = "삭제 표시 안 된 과정이 있는 강사는 삭제 표시할 수 없다"


def _render(
    count: str = COUNT, block: str = BLOCK, message: str = "과정이 있습니다."
) -> dict[str, str]:
    swagger = json.loads(_spec())
    schemas = swagger["components"]["schemas"]
    schemas["Teacher"]["properties"]["course_count"] = {
        "type": "integer",
        "description": f"파생 값: {count}",
    }
    schemas["TeacherUpdate"] = {
        "required": ["row_version"],
        "properties": {
            "row_version": {"type": "integer"},
            "name": {"type": "string"},
            "is_deleted": {"type": "boolean"},
        },
    }
    ref = {"$ref": "#/components/schemas/TeacherUpdate"}
    swagger["paths"]["/api/v1/teachers/{id}"] = {
        "patch": {
            "operationId": "API-06",
            "requestBody": {"content": {"application/json": {"schema": ref}}},
        }
    }
    erd = _erd().replace("관련: FR-02, BR-01", "관련: FR-02, BR-01, BR-04")
    rules = f"{MESSAGES.rstrip()}\n| **BR-04** | 검증 | {block} | {message} |\n"
    return render_app("courses", erd, json.dumps(swagger), rules)


def _functions(source: str) -> set[str]:
    return {node.name for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)}


def test_known_shapes_are_stamped_and_leave_no_slot() -> None:
    files = _render()
    assert {"teacher_rows", "check_teacher_br_04"} <= _functions(files["fixed_rules.py"])
    assert not {"teacher_rows", "check_teacher_br_04"} & _functions(files["rules.py"])
    assert "NotImplementedError" not in files["fixed_rules.py"]
    assert 'BusinessRuleViolation("과정이 있습니다.", br_id="BR-04")' in files["fixed_rules.py"]


def test_callers_use_the_stamped_rules() -> None:
    files = _render()
    assert "fixed_rules.check_teacher_br_04(teacher, changes)" in files["crud.py"]
    assert "rules.check_course_br_03(course, changes)" in files["crud.py"]
    assert "fixed_rules.teacher_rows()" in files["queries.py"]


def test_state_word_in_front_limits_the_rows() -> None:
    source = _render(count="삭제 표시 안 된 모집 중 과정 수")["fixed_rules.py"]
    rows = source.split("def teacher_rows")[1]
    assert 'EduCourse.objects.filter(status="open")' in rows or 'status="open"' in rows


@pytest.mark.parametrize(
    "count", ["과정 수", "삭제 표시 안 된 인기 과정 수", "삭제 표시 안 된 과정 수의 평균"]
)
def test_unknown_count_stays_a_slot(count: str) -> None:
    files = _render(count=count)
    assert "teacher_rows" in _functions(files["rules.py"])
    assert "rules.teacher_rows(" in files["queries.py"]
    assert "fixed_rules.teacher_rows" not in files["queries.py"]


@pytest.mark.parametrize(
    "block",
    [
        "과정이 있는 강사는 삭제 표시할 수 없다",
        "삭제 표시 안 된 과정이 있는 직원은 삭제 표시할 수 없다",
        "삭제 표시 안 된 과정이 있는 강사는 이름을 바꿀 수 없다",
        "삭제 표시 안 된 과정이 있는 강사는 삭제 표시할 수 없다. 관리자는 할 수 있다",
    ],
)
def test_unknown_block_stays_a_slot(block: str) -> None:
    assert "check_teacher_br_04" in _functions(_render(block=block)["rules.py"])


def test_block_without_a_message_stays_a_slot() -> None:
    assert "check_teacher_br_04" in _functions(_render(message="-")["rules.py"])


def test_every_file_is_still_valid_python() -> None:
    for source in _render().values():
        ast.parse(source)


def test_no_file_when_nothing_is_known() -> None:
    files = _render(count="과정 수", block="강사는 다섯 명을 넘을 수 없다")
    assert "fixed_rules.py" not in files and "fixed_rules" not in files["crud.py"]


def test_contract_section_is_renewed_and_keeps_the_others() -> None:
    mine = "[importlinter:contract:courses-layers]\nname = 옛것\n\n"
    old = f"[importlinter]\n\n{mine}[importlinter:contract:z]\nname = z\n"
    new = wire_contract(old, "courses")
    assert "옛것" not in new and "name = z" in new and "(fixed_rules)" in new
    assert wire_contract(new, "courses") == new


def _mixed() -> dict[str, str]:
    """찍을 수 있는 수 세기와 처음 보는 계산이 한 자료에 섞인 명세."""
    swagger = json.loads(_spec())
    course = swagger["components"]["schemas"]["Teacher"]["properties"]
    course["course_count"] = {"type": "integer", "description": f"파생 값: {COUNT}"}
    course["is_busy"] = {"type": "boolean", "description": "파생 값: 바쁜 강사인가 (BR-05)"}
    rule = "| **BR-05** | 파생 | 바쁜 강사는 이번 주 과정이 둘 이상이다 | - |"
    return render_app("courses", _erd(), json.dumps(swagger), f"{MESSAGES.rstrip()}\n{rule}\n")


def test_only_the_unknown_value_becomes_a_slot() -> None:
    files = _mixed()
    assert "teacher_rows" in _functions(files["fixed_rules.py"])
    assert "teacher_is_busy" in _functions(files["rules.py"])
    assert "teacher_rows" not in _functions(files["rules.py"])
    slot = files["rules.py"].split("def teacher_is_busy")[1].split("\ndef ")[0]
    assert "이번 주 과정이 둘 이상" in " ".join(slot.split()) and "course_count" not in slot


def test_the_list_joins_stamped_and_slot_values() -> None:
    queries = _mixed()["queries.py"]
    assert "rules.teacher_is_busy(fixed_rules.teacher_rows(), day)" in queries
    assert "rules.teacher_is_busy(fixed_rules.teacher_rows(), timezone.localdate())" in queries
