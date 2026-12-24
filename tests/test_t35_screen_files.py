"""ERD·스웨거에서 화면 정의를 찍는다."""

import ast
import json
import re

import pytest

from sf.production.app_files import render_app, wire_contract, wire_urls
from sf.production.blueprint import UnsupportedSpec
from tests.test_t35_app_generator import MESSAGES, _erd, _spec
from tests.test_t35_excel_files import TEACHER, _course, _exporting, _with_forms


def _screens(erd: str = "", swagger: str = "") -> str:
    files = render_app("courses", erd or _erd(), swagger or _spec(), MESSAGES)
    ast.parse(files["screens.py"])
    return files["screens.py"]


def _screen(source: str, path: str) -> str:
    return source.split(f'path="{path}"')[1].split("Screen(")[0]


@pytest.fixture(scope="module")
def course() -> str:
    return _screen(_screens(), "courses")


def test_input_kinds_follow_the_erd(course: str) -> None:
    items = course.split("derived=")[0]
    assert "Item('course_no', '과정 번호', 'code'" in items
    assert "Item('title', '과정 이름', 'text')" in items
    assert "Item('teacher', '강사', 'reference', target='teachers')" in items
    assert "Item('starts_on', '시작일', 'date')" in items
    assert "'choice', choices=(('open', '모집 중'), ('closed', '마감'))" in items
    assert "initial='open'" in items
    assert "Item('note', '메모', 'long', optional=True)" in items


def test_rule_numbers_are_not_shown_to_people() -> None:
    assert not re.search(r"BR-\d", _screens())


def test_derived_values_get_short_headings(course: str) -> None:
    assert "Item('is_full', '정원이 찼는가', 'yes_no')" in course.split("derived=")[1]


def test_a_row_without_a_key_is_named_by_what_it_points_to() -> None:
    erd = _erd().replace("| UNIQUE, 형식 `^ED[0-9]{4}$` | 키 (BR-01) |", "| - | |")
    order = "\n목록은 시작일이 늦은 것부터, 같으면 id 순으로 보인다.\n\n### 2.2"
    source = _screens(erd.replace("\n### 2.2", order, 1))
    title = _screen(source, "courses").split("title=")[1].split(")")[0]
    assert "'teacher__staff_no', 'teacher__name', 'starts_on', 'status'" in title


def test_same_write_functions_as_the_api(course: str) -> None:
    assert "create=create_course" in course and "update=update_course" in course
    assert "CourseCreateSerializer" in course and "CourseUpdateSerializer" in course


def test_the_excel_link_appears_only_with_a_form() -> None:
    assert "exports=True" not in _screens()
    assert _screens(_with_forms(_course(), TEACHER), _exporting()).count("exports=True") == 2


def test_the_import_link_appears_only_for_importable_forms() -> None:
    source = _screens(_with_forms(_course(), TEACHER), _exporting())
    assert "imports=True" in _screen(source, "courses")
    assert "imports=True" not in _screen(source, "teachers")


def test_an_entity_may_not_take_the_address_of_a_shared_screen() -> None:
    text = _spec().replace("/courses", "/imports")
    with pytest.raises(UnsupportedSpec, match="겹침"):
        _screens(swagger=text)


def test_screens_are_wired_after_the_api_and_above_every_layer() -> None:
    urls = wire_urls('    path("api/v1/core/", include("apps.core.api.urls")),\n', "courses")
    api, screens = urls.index("apps.courses.urls"), urls.index("apps.courses.screens")
    assert api < screens and wire_urls(urls, "courses") == urls
    assert "    (screens)\n    api | (excel)\n" in wire_contract("[importlinter]\n", "courses")


def test_range_filters_say_from_and_to() -> None:
    swagger = json.loads(_spec())
    listing = swagger["paths"]["/api/v1/courses"]["get"]
    day = {"type": "string", "format": "date"}
    names = ("starts_on_from", "starts_on_to")
    listing["parameters"] += [{"in": "query", "name": n, "schema": day} for n in names]
    source = _screens(swagger=json.dumps(swagger))
    assert "'시작일부터', 'date'" in source and "'시작일까지', 'date'" in source
