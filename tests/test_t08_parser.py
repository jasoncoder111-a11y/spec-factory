"""T-08 명세 파서(순수 도메인 함수) 테스트.

관련: T-08, F-04, BR-22, PRD §1.1(ID 체계)·§6.1(굵은 ID 정의)·§6.2(스웨거 operationId·x-req).
구현 없이 먼저 작성한 테스트다. 입력은 모두 지어낸 작은 문서다.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from sf.spec.domain import ParsedDocument, ParsedItem, document_kind, parse_document

PRD = """\
# 가짜 PRD

| 항목 | 값 |
|---|---|
| 버전·상태 | v0.4 · 초안 |

BR-01 은 머리말이라 첫 정의 앞의 참조다.

**FR-01** 학생 등록
관련: BR-02, US-01, BR-02
FR-01 자기 자신은 무시한다. NFR-15 와 ENT-07 의 안쪽 글자는 다른 ID 로 오인되면 안 된다.

**FR-02**: 성적 조회 (SC-01)

| ID | 제목 |
|---|---|
| **US-01** | 교사로서 출석을 본다 |
| **US-02** | 학부모로서 알림을 받는다 |
"""


def _by_key(doc: ParsedDocument) -> dict[str, ParsedItem]:
    return {i.key: i for i in doc.items}


def _pairs(doc: ParsedDocument) -> set[tuple[str, str]]:
    return {(r.from_key, r.to_key) for r in doc.refs}


def test_parse_document_bold_ids_are_definitions_with_title_and_line() -> None:
    """T-08, F-04, PRD §6.1: 굵게 쓴 ID가 정의이고 title은 ID 뒤 텍스트, line은 1부터."""
    doc = parse_document("2-PRD.md", PRD)
    items = {i.key: i for i in doc.items}
    assert [i.key for i in doc.items] == ["FR-01", "FR-02", "US-01", "US-02"]
    assert items["FR-01"].kind == "FR"
    assert items["FR-01"].title == "학생 등록"
    assert items["FR-01"].line == 9
    assert items["FR-02"].title == "성적 조회 (SC-01)"  # ':' 와 공백 제거
    assert doc.kind == "prd"


def test_parse_document_table_row_definition_title_strips_separators() -> None:
    """T-08, PRD §6.1: 표 행의 굵은 ID도 정의이고 title은 칸 구분자를 뺀 텍스트."""
    doc = parse_document("2-PRD.md", PRD)
    items = {i.key: i for i in doc.items}
    assert items["US-01"].title == "교사로서 출석을 본다"
    assert items["US-02"].title == "학부모로서 알림을 받는다"
    assert items["US-01"].line == 17


def test_parse_document_refs_from_is_current_definition_block() -> None:
    """T-08, BR-22: 참조의 from은 가장 가까운 앞 정의, 표 행은 그 행의 정의."""
    doc = parse_document("2-PRD.md", PRD)
    pairs = _pairs(doc)
    assert ("FR-01", "BR-02") in pairs
    assert ("FR-01", "US-01") in pairs
    assert ("FR-02", "SC-01") in pairs  # 정의 줄 자체의 참조
    for r in doc.refs:
        assert (r.link_kind, r.source) == ("derives", "document")


def test_parse_document_ignores_self_dup_and_pre_definition_refs() -> None:
    """T-08: 자기참조, 첫 정의 앞 참조는 무시하고 중복 링크는 하나로."""
    doc = parse_document("2-PRD.md", PRD)
    assert not any(r.from_key == r.to_key for r in doc.refs)
    assert not any(r.to_key == "BR-01" for r in doc.refs)
    assert [(r.from_key, r.to_key) for r in doc.refs].count(("FR-01", "BR-02")) == 1


def test_parse_document_id_needs_word_boundary() -> None:
    """T-08, PRD §1.1: NFR-15 가 FR-15 로, ENT-07 이 T-07 로 읽히지 않는다."""
    doc = parse_document("2-PRD.md", PRD)
    targets = {r.to_key for r in doc.refs}
    assert not targets & {"FR-15", "T-07", "NFR-15"}
    assert "ENT-07" in targets


def test_parse_document_plain_bold_without_id_is_not_item() -> None:
    """T-08: ID 형식이 아닌 굵은 글씨와 굵지 않은 ID는 정의가 아니다."""
    text = "**FR-01** 하나\n**중요** 문장\nBR-03 은 인용일 뿐\n**XX-01** 가짜\n"
    doc = parse_document("2-PRD.md", text)
    assert [i.key for i in doc.items] == ["FR-01"]
    assert ("FR-01", "BR-03") in _pairs(doc)


PLAN = """\
# 가짜 실행계획

- [ ] T-01 저장소 만들기
  관련: FR-01, BR-02 · 의존: 없음
- [x] T-02 파서 만들기
  관련: FR-02 · 의존: T-01
"""


def test_parse_document_plan_checkbox_lines_define_t_items() -> None:
    """T-08, F-04: 8-plan.md 의 체크박스 줄(- [ ] / - [x])이 T 정의다."""
    doc = parse_document("8-plan.md", PLAN)
    assert doc.kind == "plan"
    assert [(i.key, i.kind, i.title, i.line) for i in doc.items] == [
        ("T-01", "T", "저장소 만들기", 3),
        ("T-02", "T", "파서 만들기", 5),
    ]
    pairs = _pairs(doc)
    assert {("T-01", "FR-01"), ("T-01", "BR-02"), ("T-02", "FR-02"), ("T-02", "T-01")} <= pairs


def test_parse_document_checkbox_outside_plan_is_not_definition() -> None:
    """T-08: 체크박스 T 정의는 8-plan.md 에서만 인정한다."""
    doc = parse_document("2-PRD.md", "**FR-01** 하나\n- [ ] T-09 다른 문서\n")
    assert [i.key for i in doc.items] == ["FR-01"]


def _swagger(version: str = "1.0.0") -> str:
    op = {"operationId": "API-01", "summary": "학생 목록", "x-req": ["FR-01", "US-01"]}
    op2 = {"operationId": "API-02", "summary": "학생 등록"}
    return json.dumps(
        {
            "openapi": "3.0.3",
            "info": {"title": "가짜", "version": version},
            "paths": {"/students": {"get": op, "post": op2}},
        },
        ensure_ascii=False,
    )


def test_parse_document_swagger_operation_id_summary_and_x_req() -> None:
    """T-08, PRD §6.2: operationId 가 정의, summary 가 제목, x-req 가 realizes 참조."""
    doc = parse_document("7-swagger.json", _swagger("1.2.0"))
    assert doc.kind == "swagger"
    assert doc.version == "1.2.0"
    assert [(i.key, i.kind, i.title, i.line) for i in doc.items] == [
        ("API-01", "API", "학생 목록", None),
        ("API-02", "API", "학생 등록", None),
    ]
    assert {(r.from_key, r.to_key, r.link_kind, r.source) for r in doc.refs} == {
        ("API-01", "FR-01", "realizes", "x_req"),
        ("API-01", "US-01", "realizes", "x_req"),
    }


@pytest.mark.parametrize(
    ("filename", "kind"),
    [
        ("1-domain-definition.md", "domain"),
        ("2-PRD.md", "prd"),
        ("3-user-scenario.md", "scenario"),
        ("4-wireframes.md", "wireframe"),
        ("5-architecture.md", "architecture"),
        ("6-erd.md", "erd"),
        ("7-swagger.json", "swagger"),
        ("8-plan.md", "plan"),
        ("README.md", None),
        ("7-cli-spec.md", None),
        ("schema.sql", None),
    ],
)
def test_document_kind_maps_eight_files_and_ignores_others(filename: str, kind: str | None) -> None:
    """T-08, F-04: 파일명 → spec_document.kind, 그 밖의 파일은 None."""
    assert document_kind(filename) == kind


@pytest.mark.parametrize(
    ("text", "version"),
    [
        ("| 항목 | 값 |\n|---|---|\n| 버전 | v0.4 |\n", "v0.4"),
        ("| 항목 | 값 |\n|---|---|\n| 버전·상태 | v1.12 · 승인 |\n", "v1.12"),
        ("# 제목\n\n**FR-01** 하나\n", "v0"),
    ],
)
def test_parse_document_version_from_head_table_or_default(text: str, version: str) -> None:
    """T-08: 머리 표의 버전(·상태) 행 첫 토큰, 없으면 v0."""
    assert parse_document("2-PRD.md", text).version == version


def test_parse_document_same_input_same_result() -> None:
    """T-08, BR-22: 같은 입력은 같은 결과(content_hash 포함)."""
    a = parse_document("2-PRD.md", PRD)
    b = parse_document("2-PRD.md", PRD)
    assert a == b
    assert a.content_hash == hashlib.sha256(PRD.encode()).hexdigest()
    sw = _swagger()
    assert parse_document("7-swagger.json", sw) == parse_document("7-swagger.json", sw)


def test_parse_document_item_hash_changes_only_with_own_block() -> None:
    """T-08, BR-22: 항목 content_hash 는 정의 블록 텍스트만 반영한다."""
    base = parse_document("2-PRD.md", PRD)
    edited = parse_document("2-PRD.md", PRD.replace("관련: BR-02, US-01", "관련: BR-02, US-02"))
    b, e = _by_key(base), _by_key(edited)
    assert b["FR-01"].content_hash != e["FR-01"].content_hash
    assert b["FR-02"].content_hash == e["FR-02"].content_hash
    assert len(base.items[0].content_hash) == 64
    assert base.content_hash != edited.content_hash


def test_parsed_document_is_immutable() -> None:
    """T-08: 파싱 결과는 불변 dataclass."""
    doc = parse_document("2-PRD.md", PRD)
    with pytest.raises(AttributeError):
        doc.version = "v9"  # type: ignore[misc]
