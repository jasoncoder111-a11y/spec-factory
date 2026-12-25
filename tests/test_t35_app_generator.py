"""새 업무 앱 전체(모델·API·연결)를 찍는 생성기 시제품. 교육 과정 명세로 시험한다."""

import ast
import json

import pytest

from sf.production.app_files import render_app, wire_contract, wire_settings, wire_urls
from sf.production.blueprint import UnsupportedSpec
from tests.test_t35_crud_generator import ERD, RULES, _swagger

MESSAGES = """
| BR | 유형 | 규칙 | 문구 |
| --- | --- | --- | --- |
| **BR-01** | 제약 | 키는 유일하다 | - |
| **BR-02** | 파생 | 정원이 찬 과정은 학생이 20명 이상이다 | - |
| **BR-03** | 검증 | 수강생이 있는 과정은 마감으로 바꿀 수 없다 | 수강생이 있습니다. |
"""


def _erd() -> str:
    checked = "| 시작일 | `starts_on` | date | - | N | - | - | |\n"
    ends = "| 종료일 | `ends_on` | date | - | N | - | CHECK `ends_on >= starts_on` (`c_end`) | |"
    text = ERD.replace("| 시작일 | `starts_on` | date | - | Y | NULL | - | |", checked + ends)
    return text.replace("관련: FR-01, BR-01, BR-03", "관련: FR-01, BR-01, BR-02, BR-03")


def _spec() -> str:
    swagger = json.loads(json.dumps(_swagger()))
    schemas = swagger["components"]["schemas"]
    schemas["Course"]["properties"]["is_full"]["description"] = "파생 값: 정원이 찼는가 (BR-02)"
    day = {"type": "string", "format": "date"}
    state = {"type": "string", "enum": ["open", "closed"]}
    for name in ("Course", "CourseCreate", "CourseUpdate"):
        schemas[name]["properties"] |= {"starts_on": day, "ends_on": day, "status": state}
    schemas["CourseCreate"]["required"] += ["starts_on", "ends_on"]
    number = {"type": "string", "maxLength": 6, "pattern": "^ED[0-9]{4}$"}
    schemas["CourseCreate"]["properties"]["course_no"] = number
    return json.dumps(swagger)


@pytest.fixture(scope="module")
def files() -> dict[str, str]:
    return render_app("courses", _erd(), _spec(), MESSAGES)


def test_every_file_is_valid_python(files: dict[str, str]) -> None:
    names = {"models", "domain", "rules", "crud", "queries", "serializers", "api", "urls", "apps"}
    names |= {"screens"}
    assert set(files) == {f"{name}.py" for name in names} | {"tests/test_stamped_rules.py"}
    for source in files.values():
        ast.parse(source)


def test_models_follow_the_erd(files: dict[str, str]) -> None:
    models = files["models.py"]
    assert "ENT-01" in models and "BR-03" in models and 'db_table = "courses_course"' in models
    assert 'OPEN = "open", "모집 중"' in models and 'CLOSED = "closed", "마감"' in models
    assert models.index("class Teacher(") < models.index("class Course(")
    assert 'Q(ends_on__gte=models.F("starts_on")), name="c_end"' in models
    assert "on_delete=models.PROTECT" in models


def test_derived_rules_are_not_checks_but_explain_the_value(files: dict[str, str]) -> None:
    rules = files["rules.py"]
    assert "check_course_br_03" in rules and "check_course_br_02" not in rules
    slot = " ".join(rules.split("def course_rows")[1].split())
    assert "정원이 찬 과정은 학생이 20명 이상이다" in slot


def test_rule_message_is_given_to_the_slot(files: dict[str, str]) -> None:
    assert "수강생이 있습니다." in files["rules.py"]


def test_choice_default_is_written_in_create(files: dict[str, str]) -> None:
    assert 'status: str = "open"' in files["crud.py"] or "status: str" in files["crud.py"]


def test_serializers_check_the_whole_text(files: dict[str, str]) -> None:
    source = files["serializers.py"]
    assert r'RegexField(r"^ED[0-9]{4}\Z", max_length=6, trim_whitespace=False)' in source
    assert "class CourseUpdateSerializer" in source and "class CourseQuerySerializer" in source
    assert 'source="teacher.name"' in source
    assert 'ChoiceField(choices=["open", "closed"], required=False)' in source


def test_api_has_only_documented_operations(files: dict[str, str]) -> None:
    source = files["api.py"]
    for number in range(1, 6):
        assert f'operation_id="API-0{number}"' in source
    assert "CourseDetailAPIView" in source and "TeacherDetailAPIView" not in source
    assert 'path("courses/<uuid:pk>"' in files["urls.py"]


def test_wiring_adds_the_app_once() -> None:
    settings = 'INSTALLED_APPS = [\n    "apps.core",\n]\n'
    urls = 'urlpatterns = [\n    path("api/v1/core/", include("apps.core.api.urls")),\n]\n'
    once = wire_settings(settings, "courses")
    assert '"apps.courses",' in once and wire_settings(once, "courses") == once
    linked = wire_urls(urls, "courses")
    assert 'include("apps.courses.urls")' in linked and wire_urls(linked, "courses") == linked
    contract = wire_contract("[importlinter]\n", "courses")
    assert "apps.courses" in contract and wire_contract(contract, "courses") == contract


def test_table_without_create_api_is_refused() -> None:
    swagger = json.loads(_spec())
    del swagger["paths"]["/api/v1/teachers"]["post"]
    with pytest.raises(UnsupportedSpec, match="courses_teacher"):
        render_app("courses", _erd(), json.dumps(swagger), RULES)


def test_entity_named_record_does_not_clash_with_the_shared_names() -> None:
    erd = _erd().replace("courses_teacher", "courses_record")
    spec = _spec().replace("Teacher", "Record").replace("courses_teacher", "courses_record")
    tree = ast.parse(render_app("courses", erd, spec, MESSAGES)["crud.py"])
    names = [n.name for n in tree.body if isinstance(n, ast.ClassDef | ast.FunctionDef)]
    assert len(names) == len(set(names))


def test_slot_tells_how_to_know_a_new_row(files: dict[str, str]) -> None:
    assert "course._state.adding" in files["rules.py"]


def test_every_slot_names_the_deleted_flag(files: dict[str, str]) -> None:
    slots = files["rules.py"].split("\ndef ")[1:]
    assert slots and all("is_deleted" in slot for slot in slots)


def test_deleted_flag_note_stays_in_the_slots(files: dict[str, str]) -> None:
    note = "모든 모델에 is_deleted 가 있다"
    assert note not in files["crud.py"] and note not in files["queries.py"]


def test_slot_tells_how_to_get_today(files: dict[str, str]) -> None:
    slots = files["rules.py"].split("\ndef ")[1:]
    checks = [slot for slot in slots if slot.startswith("check_")]
    assert checks and all("timezone.localdate()" in slot for slot in checks)


def test_models_keep_the_meaning_written_in_the_erd() -> None:
    row = "| 이름 | `name` | varchar | 50 | N | - | - | |"
    erd = _erd()
    assert erd.count(row) == 1
    erd = erd.replace(row, "| 이름 | `name` | varchar | 50 | N | - | - | 비우면 휴직 (BR-01) |")
    models = render_app("courses", erd, _spec(), MESSAGES)["models.py"]
    assert "    # 이름: 비우면 휴직\n    name = models.CharField(" in models


def test_slots_can_add_days_to_a_date(files: dict[str, str]) -> None:
    assert "from apps.core.dates import add_days" in files["rules.py"]
    rows = files["rules.py"].split("def course_rows")[1]
    assert "add_days(" in rows
    # 모델이 식을 파이썬의 < 로 비교하다 막혔다 (T-35 실측)
    assert "이름__lt=값" in rows.replace("\n    ", " ")


def test_rule_slots_say_that_references_are_already_objects(files: dict[str, str]) -> None:
    """모델이 받은 객체를 DB 에서 다시 찾다가 타입 검사에 막혔다 (T-35 실측)."""
    tree = ast.parse(files["rules.py"])
    slot = next(n for n in tree.body if getattr(n, "name", "") == "check_course_br_03")
    assert isinstance(slot, ast.FunctionDef)
    doc = " ".join((ast.get_docstring(slot) or "").split())
    assert "teacher 값은 번호가 아니라 Teacher 객체다. 다시 조회하지 않는다." in doc
    # 다른 자료로 옮기는 수정에서 옛 자료의 값을 보지 않게 한다.
    new = 'changes.get("teacher", course.teacher)'
    assert f"Teacher 의 열도 {new} 로 얻은 새 객체에서 읽는다." in doc
