"""ERD 타입 time (10:30 같은 시각)을 찍는다. 시각 열이 없는 명세의 결과는 달라지지 않는다."""

import ast
import json

import pytest

from sf.production.app_files import render_app
from tests.test_t35_app_generator import MESSAGES, _erd, _spec
from tests.test_t35_excel_files import TEACHER, _course, _exporting, _with_forms

DAY_ROW = "| 시작일 | `starts_on` | date | - |"
TIME = {"type": "string", "format": "time"}


def _timed_erd(erd: str) -> str:
    lines = []
    for line in erd.splitlines():
        lines.append(line)
        if line.startswith(DAY_ROW):
            lines.append("| 여는 시각 | `opens_at` | time | - | N | - | - | |")
    assert len(lines) == len(erd.splitlines()) + 1
    return "\n".join(lines)


def _timed_swagger(text: str) -> str:
    swagger = json.loads(text)
    for name in ("Course", "CourseCreate", "CourseUpdate"):
        swagger["components"]["schemas"][name]["properties"]["opens_at"] = TIME
    swagger["components"]["schemas"]["CourseCreate"]["required"].append("opens_at")
    given = swagger["paths"]["/api/v1/courses"]["get"]["parameters"]
    given.append({"name": "opens_at_from", "in": "query", "schema": TIME})
    return json.dumps(swagger)


@pytest.fixture(scope="module")
def files() -> dict[str, str]:
    columns = (
        "과정번호→`course_no`, 이름→`title`, 강사→`teacher_id`(ENT-02 `staff_no`로 찾음), "
        "상태→`status`(모집 중·마감), 시작일→`starts_on`, 여는시각→`opens_at`, "
        "종료일→`ends_on`, 메모→`note`, 삭제→`is_deleted`"
    )
    erd = _timed_erd(_with_forms(_course(columns), TEACHER))
    return render_app("courses", erd, _timed_swagger(_exporting()), MESSAGES)


def test_every_file_is_python(files: dict[str, str]) -> None:
    for name, text in files.items():
        if name.endswith(".py"):
            ast.parse(text)


def test_the_time_goes_through_every_layer(files: dict[str, str]) -> None:
    assert "opens_at = models.TimeField()" in files["models.py"]
    shapes = 'input_formats=["%H:%M", "%H:%M:%S"]'
    assert f"opens_at = serializers.TimeField({shapes})" in files["serializers.py"]
    assert (
        f"opens_at_from = serializers.TimeField({shapes}, required=False)"
        in files["serializers.py"]
    )
    assert "from datetime import time\n" in files["crud.py"]
    assert "Item('opens_at', '여는 시각', 'time')" in files["screens.py"]
    assert "Item('opens_at_from', '여는 시각부터', 'time')" in files["screens.py"]
    assert 'clock("여는시각", "opens_at")' in files["excel.py"]
    imported = next(x for x in files["excel.py"].splitlines() if "excel.columns import" in x)
    assert "clock" in imported


def test_the_slots_are_told_how_to_count_minutes(files: dict[str, str]) -> None:
    rules = " ".join(files["rules.py"].split())
    assert "from apps.core.dates import minutes_between" in rules
    assert "minutes_between(시작 시각 식, 끝 시각 식)" in rules


def test_the_stamped_rule_tests_make_times(files: dict[str, str]) -> None:
    made = files["tests/test_stamped_rules.py"]
    assert "isinstance(field, models.TimeField)" in made
    assert "from datetime import time, timedelta" in made


def test_a_spec_without_times_is_stamped_as_before() -> None:
    text = "".join(render_app("courses", _erd(), _spec(), MESSAGES).values())
    for word in ("minutes_between", "TimeField", "clock", "import time\n", "import time,"):
        assert word not in text
