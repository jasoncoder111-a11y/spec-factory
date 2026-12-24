"""ERD·스웨거에서 정형 코드를 찍는 생성기 시제품. 비품 대여와 다른 업무(교육 과정)로 시험한다."""

import ast
import json

import pytest

from sf.production.blueprint import Entity, UnsupportedSpec, model_classes, read_entities
from sf.production.scaffold import format_message, render_crud, render_queries, render_rules

ERD = """
### 2.1 **ENT-01** 과정 (`courses_course`)

관련: FR-01, BR-01, BR-03

| 논리명 | 물리명 | 타입 | 길이 | NULL | 기본값 | 제약 | 설명 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 과정 번호 | `course_no` | varchar | 6 | N | - | UNIQUE, 형식 `^ED[0-9]{4}$` | 키 (BR-01) |
| 과정 이름 | `title` | varchar | 80 | N | - | - | |
| 강사 | `teacher_id` | char(UUID) | 32 | N | - | FK → `courses_teacher.id`, PROTECT | |
| 상태 | `status` | varchar | 20 | N | `open` | 선택지 `open`·`closed` | 모집 중·마감 (BR-03) |
| 시작일 | `starts_on` | date | - | Y | NULL | - | |
| 메모 | `note` | text | - | N | 빈 문자열 | - | |

### 2.2 **ENT-02** 강사 (`courses_teacher`)

관련: FR-02, BR-01

| 논리명 | 물리명 | 타입 | 길이 | NULL | 기본값 | 제약 | 설명 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 사번 | `staff_no` | varchar | 5 | N | - | UNIQUE, 형식 `^[0-9]{5}$` | 사람이 읽는 키 (BR-01) |
| 이름 | `name` | varchar | 50 | N | - | - | |

## 3. 데이터 도메인 정의
"""

RULES = """
| BR | 유형 | 규칙 | 반영 |
| --- | --- | --- | --- |
| **BR-01** | 제약 | 사람이 읽는 키는 유일하다 | - |
| **BR-03** | 검증 | 수강생이 있는 과정은 마감으로 바꿀 수 없다 | - |
"""

MODELS = """
class EduCourse(BaseRecord):
    class Meta:
        db_table = "courses_course"

class EduTeacher(BaseRecord):
    class Meta:
        db_table = "courses_teacher"
"""


def _body(schema: str) -> dict[str, object]:
    ref = {"$ref": f"#/components/schemas/{schema}"}
    return {"requestBody": {"content": {"application/json": {"schema": ref}}}}


def _param(name: str, description: str = "", **schema: object) -> dict[str, object]:
    return {"name": name, "in": "query", "schema": schema, "description": description}


def _swagger() -> dict[str, object]:
    uuid = {"type": "string", "format": "uuid"}
    day = {"type": "string", "format": "date", "nullable": True}
    text = {"type": "string"}
    count = {"type": "integer", "description": "파생 값: 수강생 수"}
    teacher = {"type": "string", "description": "파생 값: courses_teacher.name"}
    course = {"course_no": text, "title": text, "teacher": uuid, "starts_on": day, "note": text}
    staff = {"staff_no": text, "name": text}
    return {
        "paths": {
            "/api/v1/courses": {
                "get": {
                    "operationId": "API-01",
                    "parameters": [
                        _param("q", "번호·이름 검색", type="string"),
                        _param("teacher", type="string", format="uuid"),
                        _param("is_full", "파생 값", type="boolean"),
                        _param("starts_on_from", type="string", format="date"),
                        _param("starts_on_to", type="string", format="date"),
                        _param("page", type="integer"),
                    ],
                },
                "post": {"operationId": "API-02", **_body("CourseCreate")},
            },
            "/api/v1/courses/{id}": {"patch": {"operationId": "API-03", **_body("CourseUpdate")}},
            "/api/v1/teachers": {
                "get": {"operationId": "API-04", "parameters": [_param("q", type="string")]},
                "post": {"operationId": "API-05", **_body("TeacherCreate")},
            },
        },
        "components": {
            "schemas": {
                "Course": {
                    "description": "ENT-01 과정 (courses_course)",
                    "properties": {
                        **course,
                        "teacher_name": teacher,
                        "student_count": count,
                        "is_full": {"type": "boolean", "description": "파생 값: 정원이 찼는가"},
                    },
                },
                "CourseCreate": {
                    "required": ["course_no", "title", "teacher"],
                    "properties": course,
                },
                "CourseUpdate": {"properties": {**course, "status": text}},
                "Teacher": {"description": "ENT-02 강사 (courses_teacher)", "properties": staff},
                "TeacherCreate": {"required": ["staff_no", "name"], "properties": staff},
            }
        },
    }


def _entities(erd: str = ERD) -> tuple[Entity, ...]:
    return read_entities(erd, json.dumps(_swagger()), RULES, model_classes(MODELS))


def _functions(source: str) -> dict[str, str]:
    tree = ast.parse(source)
    return {
        node.name: ast.get_source_segment(source, node) or ""
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
    }


@pytest.mark.parametrize(
    ("label", "pattern", "expected"),
    [
        ("사번", "^[0-9]{5}$", "사번은 숫자 5자리여야 합니다."),
        ("분류 코드", "^[A-Z0-9]{2,10}$", "분류 코드는 영문 대문자·숫자 2~10자여야 합니다."),
        ("과정 번호", "^ED[0-9]{4}$", "과정 번호는 ED0000 형식이어야 합니다."),
        ("별칭", "^(a|b)+$", "별칭의 형식이 올바르지 않습니다."),
    ],
)
def test_format_message_from_pattern(label: str, pattern: str, expected: str) -> None:
    assert format_message(label, pattern) == expected


def test_read_entities_joins_erd_swagger_and_models() -> None:
    course, teacher = _entities()
    assert (course.name, course.plural, course.model) == ("course", "courses", "EduCourse")
    assert course.key is not None and course.key.column == "course_no" and course.key.br == "BR-01"
    assert course.search == ("course_no", "title")
    assert [rule.br for rule in course.rules] == ["BR-03"]
    assert [d.name for d in course.derived] == ["student_count", "is_full"]
    assert teacher.rules == () and teacher.derived == ()


def test_crud_validates_creates_and_updates() -> None:
    functions = _functions(render_crud("courses", _entities()))
    assert "과정 번호는 ED0000 형식이어야 합니다." in functions["validate_course_no"]
    create = functions["create_course"]
    assert "teacher: EduTeacher" in create and "starts_on: date | None = None" in create
    assert "status" not in create.split("->")[0]
    assert "rules.check_course_br_03(" in create
    assert "rules.check_course_br_03(" in functions["update_course"]
    assert "과정 번호가 중복됩니다." in functions["update_course"]
    assert "rules." not in functions["create_teacher"]


def test_crud_has_no_update_without_patch_operation() -> None:
    assert "update_teacher" not in _functions(render_crud("courses", _entities()))


def test_imported_columns_are_those_the_create_api_does_not_take() -> None:
    source = render_crud("courses", _entities())
    imported = source.split("class ImportedEduCourse")[1].split("def ")[0]
    assert "status: str" in imported and "title" not in imported


def test_queries_filter_search_and_order() -> None:
    functions = _functions(render_queries("courses", _entities()))
    listing = functions["list_courses"]
    assert "rules.course_rows(" in listing and 'order_by("course_no")' in listing
    assert '"starts_on_from": "starts_on__gte"' in listing
    assert '"is_full": "is_full"' in listing and "page" not in listing
    assert "rules." not in functions["list_teachers"]
    assert {"find_course", "get_course", "search_choices"} <= set(functions)


def test_rules_are_small_slots_with_the_rule_text() -> None:
    functions = _functions(render_rules("courses", _entities()))
    assert set(functions) == {"check_course_br_03", "course_rows"}
    assert "수강생이 있는 과정은 마감으로 바꿀 수 없다" in functions["check_course_br_03"]
    assert "NotImplementedError" in functions["check_course_br_03"]
    assert (
        "student_count" in functions["course_rows"] and "정원이 찼는가" in functions["course_rows"]
    )


def test_same_input_gives_same_output() -> None:
    assert render_crud("courses", _entities()) == render_crud("courses", _entities())


def test_two_unique_columns_are_refused_not_guessed() -> None:
    erd = ERD.replace(
        "| 이름 | `name` | varchar | 50 | N | - | - | |",
        "| 이름 | `name` | varchar | 50 | N | - | UNIQUE | |",
    )
    with pytest.raises(UnsupportedSpec, match="courses_teacher"):
        _entities(erd)


def test_search_word_that_matches_no_column_is_refused() -> None:
    swagger = json.dumps(_swagger(), ensure_ascii=False).replace("번호·이름 검색", "번호·별명 검색")
    with pytest.raises(UnsupportedSpec, match="별명"):
        read_entities(ERD, swagger, RULES, model_classes(MODELS))
