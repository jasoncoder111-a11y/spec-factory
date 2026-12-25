"""ERD 의 '한 번에 적기' 한 줄에서 여러 행을 한 화면에 적는 정의를 찍는다."""

import json
import re

import pytest

from sf.production.app_files import render_app
from sf.production.blueprint import UnsupportedSpec

LINE = "한 번에 적기: 작업 하나에서 항목을 모두 펼쳐 적는다. 사용 여부가 예인 것만 펼친다."
HEAD = (
    "| 논리명 | 물리명 | 타입 | 길이 | NULL | 기본값 | 제약 | 설명 |\n| "
    + " | ".join(["---"] * 8)
    + " |"
)
KIND = "| 설비 | `kind_id` | char(UUID) | 32 | N | - | FK → `a_kind.id`, PROTECT | |"
JOB = "| 작업 | `job_id` | char(UUID) | 32 | N | - | FK → `a_job.id`, PROTECT | |"
PART = "| 항목 | `part_id` | char(UUID) | 32 | N | - | FK → `a_part.id`, PROTECT | |"
NAME = "| 이름 | `name` | varchar | 20 | N | - | - | |"
USED = "| 사용 여부 | `in_use` | bool | - | N | true | - | |"
MEMO = "| 메모 | `memo` | varchar | 20 | N | 빈 문자열 | - | |"
ORDER = "목록은 id 순으로 보인다."


def _erd(line: str = LINE, part: str = KIND, mark: str = "") -> str:
    tables = {
        "설비 (`a_kind`)": [NAME],
        "작업 (`a_job`)": [KIND, NAME],
        "항목 (`a_part`)": [part, NAME, USED],
        "결과 (`a_mark`)": [JOB, PART, MEMO, *([mark] if mark else [])],
    }
    text = ""
    for number, (title, columns) in enumerate(tables.items(), 1):
        rows = "\n".join(columns)
        text += f"### 2.{number} **ENT-0{number}** {title}\n\n관련: FR-01\n\n{HEAD}\n{rows}\n\n"
        text += f"{ORDER}\n\n"
    return f"{text}{line}\n"


def _swagger(patch: bool = True, extra: str = "") -> str:
    uuid, text, flag = {"type": "string", "format": "uuid"}, {"type": "string"}, {"type": "boolean"}
    fields: dict[str, dict[str, object]] = {
        "Kind": {"name": text},
        "Job": {"kind": uuid, "name": text},
        "Part": {"kind": uuid, "name": text, "in_use": flag},
        "Mark": {"job": uuid, "part": uuid, "memo": text},
    }
    if extra:
        fields["Mark"][extra] = uuid
    paths: dict[str, object] = {}
    schemas: dict[str, object] = {}
    for name, properties in fields.items():
        low = name.lower()

        def body(schema: str) -> dict[str, object]:
            ref = {"$ref": f"#/components/schemas/{schema}"}
            return {"content": {"application/json": {"schema": ref}}}

        paths[f"/api/v1/{low}s"] = {
            "get": {"operationId": f"API-{low}-1", "parameters": []},
            "post": {"operationId": f"API-{low}-2", "requestBody": body(f"{name}Create")},
        }
        if patch or name != "Mark":
            changed = {"operationId": f"API-{low}-3", "requestBody": body(f"{name}Update")}
            paths[f"/api/v1/{low}s/{{id}}"] = {"patch": changed}
        schemas[name] = {"description": f"자료 (a_{low})", "properties": properties}
        required = [key for key in properties if key not in ("memo", "in_use")]
        schemas[f"{name}Create"] = {"properties": properties, "required": required}
        schemas[f"{name}Update"] = {"properties": properties}
    return json.dumps({"paths": paths, "components": {"schemas": schemas}})


def _screens(erd: str, swagger: str = "") -> str:
    return " ".join(render_app("a", erd, swagger or _swagger(), "")["screens.py"].split())


def test_the_line_becomes_a_sheet() -> None:
    text = _screens(_erd())
    assert "from apps.core.sheets import Sheet, SheetSet" in text
    made = re.search(r"SHEETS = \((.*?)\) urlpatterns", text)
    assert made is not None
    for piece in ('path="marks"', 'parent="job"', 'item="part"', 'shared=("kind", "kind")'):
        assert piece in made[1]
    assert 'only="in_use"' in made[1]
    assert "SheetSet(SCREENS, SHEETS).urls()" in text


def test_the_second_sentence_is_optional() -> None:
    text = _screens(_erd(LINE.split(" 사용 여부가")[0]))
    assert "Sheet(" in text and "only=" not in text


def test_without_the_line_nothing_changes() -> None:
    text = _screens(_erd(""))
    assert "sheets" not in text and "ScreenSet(SCREENS).urls()" in text


@pytest.mark.parametrize(
    ("erd", "said"),
    [
        (_erd("한 번에 적기: 대충 적는다."), "한 번에 적기"),
        (_erd(LINE.replace("작업 하나", "일감 하나")), "일감"),
        (_erd(LINE.replace("사용 여부", "이름")), "이름"),
        (_erd(part=NAME.replace("이름", "별명").replace("name", "nick")), "함께 가리키는"),
    ],
)
def test_what_cannot_be_read_is_refused(erd: str, said: str) -> None:
    swagger = _swagger()
    if "nick" in erd:
        data = json.loads(swagger)
        for name in ("Part", "PartCreate", "PartUpdate"):
            schema = data["components"]["schemas"][name]
            schema["properties"].pop("kind")
            schema["properties"]["nick"] = {"type": "string"}
        data["components"]["schemas"]["PartCreate"]["required"] = ["nick", "name"]
        swagger = json.dumps(data)
    with pytest.raises(UnsupportedSpec, match=said):
        _screens(erd, swagger)


def test_rows_that_cannot_be_edited_or_point_elsewhere_are_refused() -> None:
    with pytest.raises(UnsupportedSpec, match="수정 API"):
        _screens(_erd(), _swagger(patch=False))
    third = KIND.replace("설비", "다른 설비").replace("kind_id", "spare_id")
    with pytest.raises(UnsupportedSpec, match="다른 설비"):
        _screens(_erd(mark=third), _swagger(extra="spare"))
