"""명세의 엑셀 양식 표에서 양식 정의와 내보내기 API 를 찍는다."""

import ast
import json

import pytest

from sf.production.app_files import render_app, wire_contract
from sf.production.blueprint import UnsupportedSpec
from tests.test_t35_app_generator import MESSAGES, _erd, _spec

SYSTEM = "`id`, `row_version`, `updated_at`"
TEACHER = f"| 강사 | v1 | 아니오 (내보내기만) | {SYSTEM}, 사번→`staff_no`, 강사이름→`name` |"


def _course(columns: str = "") -> str:
    default = (
        "과정번호→`course_no`, 이름→`title`, 강사→`teacher_id`(ENT-02 `staff_no`로 찾음), "
        "상태→`status`(모집 중·마감), 시작일→`starts_on`, 종료일→`ends_on`, 메모→`note`, "
        "삭제→`is_deleted`"
    )
    return f"| 과정 | v1 | 예 | {SYSTEM}, {columns or default} |"


def _with_forms(*rows: str) -> str:
    head = "| 양식 이름 | 버전 | 가져오기 | 엑셀 열 → 모델 필드 |\n| --- | --- | --- | --- |\n"
    return f"{_erd()}\n\n## 6. 엑셀 양식과 컬럼 대응\n\n{head}" + "\n".join(rows) + "\n"


def _exporting(names: tuple[str, ...] = ("courses", "teachers")) -> str:
    swagger = json.loads(_spec())
    resource = {"in": "path", "name": "resource", "schema": {"type": "string", "enum": [*names]}}
    operation = {"operationId": "API-C09", "x-req": ["FR-07"], "parameters": [resource]}
    swagger["paths"]["/api/v1/{resource}/export.xlsx"] = {"get": operation}
    return json.dumps(swagger)


@pytest.fixture(scope="module")
def excel() -> str:
    return render_app("courses", _with_forms(_course(), TEACHER), _exporting(), MESSAGES)[
        "excel.py"
    ]


def test_a_spec_without_forms_gets_no_excel_code() -> None:
    files = render_app("courses", _erd(), _spec(), MESSAGES)
    assert "excel.py" not in files
    assert "excel" not in files["apps.py"] and "export.xlsx" not in files["urls.py"]


def test_columns_follow_the_erd_types(excel: str) -> None:
    ast.parse(excel)
    assert 'text("과정번호", "course_no")' in excel
    assert 'Column("시작일", "starts_on")' in excel
    assert 'choice("상태", "status", Course.Status.choices)' in excel
    assert 'yes_no("삭제", "is_deleted")' in excel


def test_a_foreign_key_is_written_as_the_readable_key(excel: str) -> None:
    assert 'Reference("강사", "teacher", target=Teacher, key="staff_no")' in " ".join(excel.split())


def test_only_importable_forms_are_registered(excel: str) -> None:
    assert "IMPORT_FORMS = (COURSE_FORM,)" in excel
    assert "write=refuse" in excel.split("TEACHER_FORM = ")[1].split("\n)")[0]


def test_rows_are_written_by_the_same_functions_as_the_screen(excel: str) -> None:
    form = excel.split("COURSE_FORM = ")[1].split("TEACHER")[0]
    assert "CourseUpdateSerializer, create_course, update_course" in " ".join(form.split())


def test_export_uses_the_list_filters_and_keeps_deleted_rows(excel: str) -> None:
    assert "CourseQuerySerializer" in excel and "include_deleted=True" in excel
    files = render_app("courses", _with_forms(_course(), TEACHER), _exporting(), MESSAGES)
    assert '"<str:resource>/export.xlsx"' in files["urls.py"]
    assert "register(form)" in files["apps.py"]


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (_course("과정번호→`nope`"), "nope"),
        (_course("과정번호→`course_no`"), "빠진 열"),
        (_course("과정번호"), "과정번호"),
        (TEACHER.replace("강사 |", "교실 |", 1), "교실"),
    ],
)
def test_a_form_that_does_not_fit_the_erd_is_refused(row: str, message: str) -> None:
    with pytest.raises(UnsupportedSpec, match=message):
        render_app("courses", _with_forms(row), _exporting(), MESSAGES)


def test_the_swagger_must_name_the_same_resources() -> None:
    with pytest.raises(UnsupportedSpec, match="export"):
        render_app("courses", _with_forms(TEACHER), _spec(), MESSAGES)
    with pytest.raises(UnsupportedSpec, match="courses"):
        render_app("courses", _with_forms(TEACHER), _exporting(), MESSAGES)


def test_the_layer_contract_allows_the_excel_file() -> None:
    assert "    api | (excel)\n" in wire_contract("[importlinter]\n", "courses")
