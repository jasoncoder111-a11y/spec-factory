"""T-09 명세 점검 규칙(R-01~R-09) 단위 테스트: 작은 가짜 문서 dict 로 check_package 를 부른다.

관련: T-09, F-04, AC-04.1~04.3, R-01~R-09, BR-05.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
구현이 맞춰야 할 것: sf.spec.domain.Violation(rule, file, line, message, ref),
check_package(docs) -> CheckReport(violations, rules_passed, item_count, link_count),
ParsedRef.line (int | None = None). 스웨거 위반의 line 은 JSON 포인터 문자열(예: "/paths/...").
"""

from __future__ import annotations

from typing import Any

import pytest

from sf.spec.domain import ParsedRef, Violation, check_package, parse_document
from tests.t09_docs import (
    ARCH,
    DOMAIN,
    ERD,
    PLAN,
    PLAN_HEAD,
    PRD,
    SCENARIO,
    SWAGGER,
    WIREFRAME,
    appended,
    line_of,
    replaced,
    task,
    valid_docs,
    with_swagger,
)

ALL_RULES = [f"R-0{n}" for n in range(1, 10)]


def _hits(docs: dict[str, str], rule: str) -> list[Violation]:
    return [v for v in check_package(docs).violations if v.rule == rule]


def _only(docs: dict[str, str], rule: str) -> Violation:
    hits = _hits(docs, rule)
    assert len(hits) == 1, f"{rule} 위반이 정확히 1건이어야 한다: {hits}"
    return hits[0]


def _plan(*tasks: str) -> dict[str, str]:
    return {**valid_docs(), PLAN: PLAN_HEAD + "".join(tasks)}


# ---------------------------------------------------------------- 공통


def test_check_package_valid_docs_no_violation_all_rules_passed() -> None:
    """T-09, AC-04.1: 위반이 없으면 위반 0건, 규칙 9개 모두 통과."""
    report = check_package(valid_docs())
    assert report.violations == []
    assert report.rules_passed == ALL_RULES
    assert report.item_count == 8
    assert report.link_count > 0


def test_check_package_same_input_same_result_regardless_of_dict_order() -> None:
    """T-09, AC-04.3: 같은 입력이면 같은 결과, 문서를 넘기는 순서와 무관."""
    docs = replaced(valid_docs(), PRD, "관련: BR-01, US-01", "관련: BR-99, US-01, FR-98")
    first = check_package(docs)
    assert check_package(docs) == first
    assert check_package(dict(reversed(list(docs.items())))) == first


def test_check_package_violations_sorted_by_rule_file_line() -> None:
    """T-09, AC-04.3: 위반은 (규칙, 파일, 줄) 순으로 정렬돼 나온다."""
    docs = replaced(valid_docs(), PRD, "관련: BR-01, US-01", "관련: BR-97, US-01, FR-98")
    docs = replaced(docs, SCENARIO, "관련: US-01", "관련: FR-01")  # R-03 위반
    docs = replaced(docs, DOMAIN, "- 제약조건: 학번 유일\n", "")  # 셋 다 지워야 R-07 위반
    docs = replaced(docs, DOMAIN, "- 검증 코드: validate_student_no\n", "")
    docs = replaced(docs, DOMAIN, "- 테스트: test_student_no_unique\n", "")  # R-07 위반
    report = check_package(docs)
    rules = [v.rule for v in report.violations]
    assert rules == sorted(rules)
    assert {"R-01", "R-03", "R-07"} <= set(rules)
    cites = [v for v in report.violations if v.rule == "R-01"]
    assert [v.line for v in cites] == sorted(v.line for v in cites if isinstance(v.line, int))
    assert set(report.rules_passed).isdisjoint({"R-01", "R-03", "R-07"})


# ---------------------------------------------------------------- parse_document 보강


def test_parse_document_definition_in_code_block_is_ignored() -> None:
    """T-09, R-01 (T-08 알려진 한계): 코드 블록 안의 굵은 ID 는 정의가 아니고 줄 번호는 유지된다."""
    text = "**FR-01** 실제\n관련: BR-01\n\n```text\n**FR-02** 예시\n```\n\n**FR-03** 다음\n"
    doc = parse_document(PRD, text)
    assert [(i.key, i.line) for i in doc.items] == [("FR-01", 1), ("FR-03", 8)]


def test_parse_document_plan_task_in_code_block_is_ignored() -> None:
    """T-09, R-01: 실행계획의 코드 블록 안 `- [ ] T-xx` 도 정의가 아니다."""
    text = "```\n- [ ] T-09 예시\n```\n- [ ] T-01 실제\n  관련: FR-01\n"
    doc = parse_document(PLAN, text)
    assert [i.key for i in doc.items] == ["T-01"]


def test_parse_document_ref_has_line_of_first_citation() -> None:
    """T-09, R-01: ParsedRef.line 은 그 참조가 처음 나온 줄(1부터)이다."""
    text = "**FR-01** 가\n\n관련: BR-01, US-01\n관련: BR-01\n"
    doc = parse_document(PRD, text)
    assert {r.to_key: r.line for r in doc.refs} == {"BR-01": 3, "US-01": 3}


def test_parse_document_table_row_ref_line_is_row_line() -> None:
    """T-09, R-01: 표 행 정의의 참조 줄 번호는 그 행의 줄이다."""
    text = "| ID | 기능 |\n| --- | --- |\n| **FR-01** | 기능 BR-02 |\n"
    doc = parse_document(PRD, text)
    assert [(r.to_key, r.line) for r in doc.refs] == [("BR-02", 3)]


def test_parse_document_swagger_ref_line_is_none() -> None:
    """T-09, R-01: 스웨거 참조(x-req)는 줄 번호가 없다."""
    doc = parse_document(SWAGGER, valid_docs()[SWAGGER])
    assert doc.refs and all(r.line is None for r in doc.refs)


def test_parsed_ref_line_defaults_to_none() -> None:
    """T-09: 기존 호출(인자 4개)은 그대로 되고 line 은 None 이다."""
    assert ParsedRef("FR-01", "BR-01", "derives", "document").line is None


# ---------------------------------------------------------------- R-01 ID 정의·인용


def test_r01_duplicate_definition_same_file_reports_second_location() -> None:
    """T-09, R-01, AC-04.2: 같은 ID 를 또 정의하면 두 번째 정의 위치(파일·줄)가 위반이다."""
    docs = appended(valid_docs(), PRD, "\n**FR-01** 중복 정의\n")
    v = _only(docs, "R-01")
    assert (v.file, v.line, v.ref) == (PRD, line_of(docs[PRD], "중복 정의"), "FR-01")
    assert "FR-01" in v.message


def test_r01_duplicate_definition_across_files_reports_later_file() -> None:
    """T-09, R-01: 문서가 달라도 정의는 패키지에서 한 번. 뒤 문서의 정의가 위반이다."""
    docs = appended(valid_docs(), SCENARIO, "\n**FR-01** 시나리오에서 또 정의\n")
    v = _only(docs, "R-01")
    assert (v.file, v.ref) == (SCENARIO, "FR-01")
    assert v.line == line_of(docs[SCENARIO], "시나리오에서 또 정의")


def test_r01_three_definitions_report_second_and_third() -> None:
    """T-09, R-01: 두 번째 이후 정의마다 위반이 하나씩 나온다."""
    docs = appended(valid_docs(), PRD, "\n**FR-01** 둘째\n\n**FR-01** 셋째\n")
    lines = sorted(v.line for v in _hits(docs, "R-01") if isinstance(v.line, int))
    assert lines == [line_of(docs[PRD], "둘째"), line_of(docs[PRD], "셋째")]


def test_r01_undefined_citation_reports_every_citation_location() -> None:
    """T-09, R-01, AC-04.2: 정의 없는 ID 를 인용한 위치마다 위반(파일·줄)이 나온다."""
    docs = replaced(valid_docs(), PRD, "관련: BR-01, US-01", "관련: BR-01, US-01, FR-99")
    docs = appended(docs, SCENARIO, "FR-99 도 필요하다\n")
    hits = _hits(docs, "R-01")
    assert sorted((v.file, v.line, v.ref) for v in hits if isinstance(v.line, int)) == sorted(
        [
            (PRD, line_of(docs[PRD], "FR-99"), "FR-99"),
            (SCENARIO, line_of(docs[SCENARIO], "FR-99"), "FR-99"),
        ]
    )


def test_r01_swagger_x_req_to_undefined_id_is_violation() -> None:
    """T-09, R-01: 스웨거 x-req 가 정의 없는 FR 을 가리키면 7-swagger.json 위반."""
    docs = with_swagger(
        valid_docs(), lambda s: s["paths"]["/students"]["get"].update({"x-req": ["FR-01", "FR-99"]})
    )
    hits = [v for v in _hits(docs, "R-01") if v.ref == "FR-99"]
    assert [v.file for v in hits] == [SWAGGER]
    assert isinstance(hits[0].line, str) and hits[0].line.startswith("/paths")


def test_r01_definition_inside_code_block_is_not_duplicate() -> None:
    """T-09, R-01: 코드 블록 안의 정의 모양은 중복 정의로 치지 않는다 (T-08 한계 해소)."""
    docs = appended(valid_docs(), PRD, "\n```text\n**FR-01** 예시\n```\n")
    assert _hits(docs, "R-01") == []


def test_r01_prefixed_words_are_not_ids() -> None:
    """T-09, R-01: NFR-15·F-04·AC-04.1 같은 다른 체계의 이름은 ID 로 읽지 않는다."""
    docs = appended(valid_docs(), PRD, "\nNFR-15 와 F-04, AC-04.1 은 공장 요구사항이다\n")
    assert _hits(docs, "R-01") == []


# ---------------------------------------------------------------- R-02 FR→US, US 체크리스트


def test_r02_fr_without_us_is_violation_at_definition_line() -> None:
    """T-09, R-02, AC-04.2: US 와 연결 없는 FR 은 정의 위치에서 위반."""
    docs = appended(valid_docs(), PRD, "\n**FR-02** 외톨이 기능\n")
    v = _only(docs, "R-02")
    assert (v.file, v.line, v.ref) == (PRD, line_of(docs[PRD], "**FR-02**"), "FR-02")


def test_r02_fr_linked_only_from_us_side_passes() -> None:
    """T-09, R-02: FR→US 가 아니라 US→FR 로만 이어져도 연결로 본다 (어느 방향이든)."""
    docs = replaced(valid_docs(), PRD, "관련: BR-01, US-01", "관련: BR-01")
    docs = replaced(docs, PRD, "- 체크리스트:\n", "관련: FR-01\n- 체크리스트:\n")
    assert _hits(docs, "R-02") == []


def test_r02_us_without_checkbox_is_violation() -> None:
    """T-09, R-02: 정의 블록에 체크박스 줄이 없는 US 는 위반."""
    docs = replaced(valid_docs(), PRD, "  - [ ] 저장하면 목록에 나온다\n", "")
    v = _only(docs, "R-02")
    assert (v.file, v.line, v.ref) == (PRD, line_of(docs[PRD], "**US-01**"), "US-01")


def test_r02_us_with_checked_checkbox_passes() -> None:
    """T-09, R-02: `- [x]` 도 체크박스다."""
    docs = replaced(valid_docs(), PRD, "  - [ ] 저장하면", "  - [x] 저장하면")
    assert _hits(docs, "R-02") == []


# ---------------------------------------------------------------- R-03 US→SC


def test_r03_us_without_sc_is_violation() -> None:
    """T-09, R-03: SC 와 연결 없는 US 는 위반."""
    docs = replaced(valid_docs(), SCENARIO, "관련: US-01", "관련: FR-01")
    v = _only(docs, "R-03")
    assert (v.file, v.line, v.ref) == (PRD, line_of(docs[PRD], "**US-01**"), "US-01")


def test_r03_us_linked_only_from_us_side_passes() -> None:
    """T-09, R-03: US 가 SC 를 인용하는 방향만 있어도 통과."""
    docs = replaced(valid_docs(), SCENARIO, "관련: US-01", "관련: FR-01")
    docs = replaced(docs, PRD, "- 체크리스트:\n", "관련: SC-01\n- 체크리스트:\n")
    assert _hits(docs, "R-03") == []


# ---------------------------------------------------------------- R-04 WF→US, 화면 흐름


def test_r04_wf_without_us_is_violation_at_definition_line() -> None:
    """T-09, R-04, AC-04.2: US 와 연결 없는 WF 는 4-wireframes.md 정의 줄에서 위반."""
    docs = replaced(valid_docs(), WIREFRAME, "관련: US-01", "관련: SC-01")
    v = _only(docs, "R-04")
    assert (v.file, v.line, v.ref) == (WIREFRAME, line_of(docs[WIREFRAME], "**WF-01**"), "WF-01")


def test_r04_wf_linked_only_from_us_side_passes() -> None:
    """T-09, R-04: US 가 WF 를 인용하는 방향도 연결이다."""
    docs = replaced(valid_docs(), WIREFRAME, "관련: US-01", "관련: SC-01")
    docs = replaced(docs, PRD, "- 체크리스트:\n", "관련: WF-01\n- 체크리스트:\n")
    assert _hits(docs, "R-04") == []


def test_r04_wf_missing_from_mermaid_edge_is_violation() -> None:
    """T-09, R-04: mermaid 블록의 `-->` 줄에 WF 키가 없으면 위반."""
    docs = replaced(valid_docs(), WIREFRAME, "W01[WF-01 목록] --> W01", "W01[WF-01 목록]")
    v = _only(docs, "R-04")
    assert (v.file, v.line, v.ref) == (WIREFRAME, line_of(docs[WIREFRAME], "**WF-01**"), "WF-01")


# ---------------------------------------------------------------- R-05 API→FR, 필드→ERD


def test_r05_business_api_without_fr_in_x_req_is_violation() -> None:
    """T-09, R-05: 업무 API 의 x-req 에 FR 이 없으면 7-swagger.json 위반(JSON 포인터)."""
    docs = with_swagger(
        valid_docs(), lambda s: s["paths"]["/students"]["get"].update({"x-req": ["US-01"]})
    )
    v = _only(docs, "R-05")
    assert (v.file, v.ref) == (SWAGGER, "API-01")
    assert isinstance(v.line, str) and v.line.startswith("/paths/~1students/get")


def test_r05_common_api_without_fr_is_not_checked() -> None:
    """T-09, R-05: 공통 API(API-Cxx)는 x-req 에 FR 이 없어도 된다."""

    def add_common(spec: dict[str, Any]) -> None:
        spec["paths"]["/core/info"] = {
            "get": {"operationId": "API-C01", "summary": "앱 정보", "x-req": ["US-01"]}
        }

    assert _hits(with_swagger(valid_docs(), add_common), "R-05") == []


def test_r05_property_missing_from_erd_is_violation_with_json_pointer() -> None:
    """T-09, R-05, AC-04.2: 업무 API 가 참조하는 스키마의 속성이 6-erd.md 에 없으면 위반."""

    def add_field(spec: dict[str, Any]) -> None:
        spec["components"]["schemas"]["Student"]["properties"]["completed_on"] = {"type": "string"}

    v = _only(with_swagger(valid_docs(), add_field), "R-05")
    assert v.file == SWAGGER
    assert isinstance(v.line, str) and v.line.startswith("/components/schemas/Student")
    assert "completed_on" in v.message


def test_r05_property_must_match_whole_word_in_erd() -> None:
    """T-09, R-05: 속성 이름은 단어로 등장해야 한다. `zipcode` 안의 `code` 는 세지 않는다."""

    def add_field(spec: dict[str, Any]) -> None:
        spec["components"]["schemas"]["Student"]["properties"]["code"] = {"type": "string"}

    docs = appended(valid_docs(), ERD, "\n우편 항목 zipcode 도 있다\n")
    assert [v.message for v in _hits(with_swagger(docs, add_field), "R-05")] != []


def test_r05_property_in_backticks_or_plain_word_passes() -> None:
    """T-09, R-05: ERD 본문에 백틱 안(`student_no`)이든 그냥(name)이든 단어로 있으면 통과."""
    assert _hits(valid_docs(), "R-05") == []


def test_r05_schema_not_used_by_business_api_is_not_checked() -> None:
    """T-09, R-05: 업무 API 가 $ref 하지 않는 스키마(Error, 미사용)는 검사하지 않는다."""

    def add_schemas(spec: dict[str, Any]) -> None:
        spec["components"]["schemas"]["Error"] = {
            "type": "object",
            "properties": {"zzz_unknown": {"type": "string"}},
        }
        spec["components"]["schemas"]["Orphan"] = {
            "type": "object",
            "properties": {"zzz_field": {"type": "string"}},
        }

    assert _hits(with_swagger(valid_docs(), add_schemas), "R-05") == []


# ---------------------------------------------------------------- R-06 ENT 연결, M:N 금지

_ENT_2 = "\n**ENT-02** loan 대여\n- 컬럼: `loan_no`\n"


def test_r06_ent_without_api_or_br_is_violation() -> None:
    """T-09, R-06: API 도 BR 도 연결되지 않은 ENT 는 정의 위치에서 위반."""
    docs = appended(valid_docs(), ERD, _ENT_2)
    v = _only(docs, "R-06")
    assert (v.file, v.line, v.ref) == (ERD, line_of(docs[ERD], "**ENT-02**"), "ENT-02")


def _x_req_ent(spec: dict[str, Any]) -> None:
    spec["paths"]["/students"]["get"]["x-req"] = ["FR-01", "ENT-02"]


def _description_ent(spec: dict[str, Any]) -> None:
    spec["paths"]["/students"]["get"]["description"] = "ENT-02 를 읽는다"


@pytest.mark.parametrize("how", ["br_cites_ent", "api_x_req", "api_description"])
def test_r06_ent_linked_any_direction_passes(how: str) -> None:
    """T-09, R-06: BR 이 ENT 를 인용, API x-req 또는 설명에 ENT 키가 있으면 통과."""
    docs = appended(valid_docs(), ERD, _ENT_2)
    if how == "br_cites_ent":
        docs = appended(docs, DOMAIN, "관련: ENT-02\n")
    elif how == "api_x_req":
        docs = with_swagger(docs, _x_req_ent)
    else:
        docs = with_swagger(docs, _description_ent)
    assert _hits(docs, "R-06") == []


@pytest.mark.parametrize("notation", ["}o--o{", "}|--|{", "}o--|{", "}|--o{"])
def test_r06_many_to_many_in_erd_diagram_is_violation(notation: str) -> None:
    """T-09, R-06: erDiagram 의 M:N 표기는 위반, 위치는 그 줄."""
    docs = replaced(valid_docs(), ERD, "STUDENT ||--o{ LOAN", f"STUDENT {notation} LOAN")
    v = _only(docs, "R-06")
    assert (v.file, v.line) == (ERD, line_of(docs[ERD], notation))


def test_r06_one_to_many_passes() -> None:
    """T-09, R-06: 1:N(`||--o{`)은 위반이 아니다."""
    assert _hits(valid_docs(), "R-06") == []


# ---------------------------------------------------------------- R-07 BR 검증 근거

_BR_2 = "\n**BR-02** 이름은 필수다\n"


def test_r07_br_without_constraint_code_or_test_is_violation() -> None:
    """T-09, R-07, BR-05: 제약조건·검증 코드·테스트가 하나도 없는 BR 은 위반."""
    docs = appended(valid_docs(), DOMAIN, _BR_2)
    v = _only(docs, "R-07")
    assert (v.file, v.line, v.ref) == (DOMAIN, line_of(docs[DOMAIN], "**BR-02**"), "BR-02")


@pytest.mark.parametrize("word", ["제약조건", "검증 코드", "테스트"])
def test_r07_br_with_any_one_of_three_passes(word: str) -> None:
    """T-09, R-07: 셋 중 하나만 있어도 통과."""
    docs = appended(valid_docs(), DOMAIN, f"{_BR_2}- {word}: 있음\n")
    assert _hits(docs, "R-07") == []


def test_r07_evidence_in_next_br_block_does_not_count() -> None:
    """T-09, R-07: 다음 BR 블록에 있는 말은 앞 BR 의 근거가 아니다."""
    docs = appended(valid_docs(), DOMAIN, f"{_BR_2}\n**BR-03** 셋째\n- 테스트: 있음\n")
    assert [v.ref for v in _hits(docs, "R-07")] == ["BR-02"]


# ---------------------------------------------------------------- R-08 실행계획


def test_r08_task_without_condition_checkbox_is_violation() -> None:
    """T-09, R-08: 완료 조건 체크박스가 없는 T 는 위반 (T 줄 자체의 체크박스는 세지 않는다)."""
    docs = _plan(task("T-01"), task("T-02", conditions=0))
    v = _only(docs, "R-08")
    assert (v.file, v.line, v.ref) == (PLAN, line_of(docs[PLAN], "- [ ] T-02"), "T-02")


def test_r08_task_without_fr_us_api_ent_is_violation() -> None:
    """T-09, R-08: 관련에 FR·US·API·ENT 가 하나도 없는 T(BR 만 있음)는 위반."""
    docs = _plan(task("T-01"), task("T-02", related="BR-01"))
    assert [v.ref for v in _hits(docs, "R-08")] == ["T-02"]


def test_r08_dependency_cycle_reports_each_task_in_cycle_only() -> None:
    """T-09, R-08: 순환에 든 T 마다 위반 하나. 순환에 의존만 하는 T 는 위반이 아니다."""
    docs = _plan(
        task("T-01", depends="T-02"), task("T-02", depends="T-01"), task("T-03", depends="T-01")
    )
    hits = _hits(docs, "R-08")
    assert sorted(v.ref or "" for v in hits) == ["T-01", "T-02"]
    assert all(v.file == PLAN for v in hits)


def test_r08_backend_depending_on_frontend_directly_is_violation() -> None:
    """T-09, R-08: be·db 영역 T 가 fe 영역 T 에 의존하면 위반."""
    docs = _plan(task("T-01", area="db", depends="T-02"), task("T-02", area="fe"))
    v = _only(docs, "R-08")
    assert (v.line, v.ref) == (line_of(docs[PLAN], "- [ ] T-01"), "T-01")


def test_r08_backend_depending_on_frontend_indirectly_is_violation() -> None:
    """T-09, R-08: 간접 의존(be → be → fe)도 위반. 둘 다 보고한다."""
    docs = _plan(
        task("T-01", area="db", depends="T-03"),
        task("T-03", area="be", depends="T-02"),
        task("T-02", area="fe"),
    )
    assert sorted(v.ref or "" for v in _hits(docs, "R-08")) == ["T-01", "T-03"]


def test_r08_frontend_depending_on_backend_passes() -> None:
    """T-09, R-08: fe 가 be 에 의존하는 것은 정상 방향이다."""
    docs = _plan(task("T-01", area="be"), task("T-02", area="fe", depends="T-01"))
    assert _hits(docs, "R-08") == []


def test_r08_undefined_api_cited_by_task_reported_by_r08_and_r01() -> None:
    """T-09, R-08, R-01: T 가 인용한 API 가 정의돼 있지 않으면 R-08 로도 보고한다 (R-01 과 별도)."""
    docs = _plan(task("T-01", related="FR-01, API-99"))
    v = _only(docs, "R-08")
    assert (v.file, v.line, v.ref) == (PLAN, line_of(docs[PLAN], "API-99"), "API-99")
    assert any(x.ref == "API-99" for x in _hits(docs, "R-01"))


def test_r08_undefined_ent_cited_by_task_is_violation() -> None:
    """T-09, R-08: 정의 없는 ENT 인용도 R-08 위반."""
    docs = _plan(task("T-01", related="FR-01, ENT-77"))
    assert [v.ref for v in _hits(docs, "R-08")] == ["ENT-77"]


# ---------------------------------------------------------------- R-09 기술 버전 일치


def _violations_mention(docs: dict[str, str], word: str) -> list[Violation]:
    return [v for v in _hits(docs, "R-09") if word in v.message]


def test_r09_django_version_mismatch_is_violation() -> None:
    """T-09, R-09: 세 문서의 Django 첫 버전이 다르면 위반."""
    docs = replaced(valid_docs(), ARCH, "Django 6.1", "Django 6.0")
    assert _violations_mention(docs, "Django") != []
    assert _violations_mention(docs, "Python") == []


def test_r09_python_version_mismatch_is_violation() -> None:
    """T-09, R-09: Python 첫 버전이 다르면 위반."""
    docs = replaced(valid_docs(), PRD, "Python 3.15", "Python 3.14")
    assert _violations_mention(docs, "Python") != []


def test_r09_version_missing_in_one_document_is_violation() -> None:
    """T-09, R-09: 한 문서에 Python 버전이 없어도 위반."""
    docs = replaced(valid_docs(), PLAN, "Python 3.15, ", "")
    assert _violations_mention(docs, "Python") != []


def test_r09_sqlite_missing_in_a_document_is_violation() -> None:
    """T-09, R-09: SQLite 가 세 문서 모두에 있어야 한다."""
    docs = replaced(valid_docs(), ARCH, ", SQLite 를", " 를")
    assert _violations_mention(docs, "SQLite") != []


def test_r09_only_first_occurrence_counts() -> None:
    """T-09, R-09: 문서 안의 첫 등장 버전만 본다. 뒤에 다른 버전이 나와도 통과."""
    docs = appended(valid_docs(), ARCH, "\n옛 버전은 Python 3.12, Django 5.2 였다\n")
    assert _hits(docs, "R-09") == []


def test_r09_matching_versions_pass() -> None:
    """T-09, R-09: 세 문서가 같은 버전이고 SQLite 가 있으면 통과."""
    assert "R-09" in check_package(valid_docs()).rules_passed
