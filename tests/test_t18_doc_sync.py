"""T-18 문서-코드 동기화 검사: 도메인·서비스 단위 테스트.

관련: T-18, F-08, AC-08.1~08.3, ERD §7, PRD §7.2 검사 11·12, BR-22.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sf.gate.domain import (
    DocSyncReport,
    ModelInfo,
    SchemaEntry,
    SyncFinding,
    check_ent_trace,
    compare_erd_tables,
    compare_openapi,
    compare_schema,
    parse_schema_sql,
    render_schema_sql,
)
from sf.gate.ports import BackendInspector
from sf.gate.services import check_doc_sync

TABLE_SQL = "CREATE TABLE records_record (id char(32) NOT NULL PRIMARY KEY, title varchar(50))"
INDEX_SQL = "CREATE INDEX records_record_title ON records_record (title)"


def _api(paths: dict[str, list[str]], schemas: dict[str, list[str]]) -> dict[str, Any]:
    return {
        "paths": {p: {m: {} for m in ms} for p, ms in paths.items()},
        "components": {
            "schemas": {n: {"properties": {f: {} for f in fs}} for n, fs in schemas.items()}
        },
    }


def _targets(findings: list[SyncFinding]) -> list[str]:
    return [f.target for f in findings]


# --- compare_openapi ---------------------------------------------------------


def test_compare_openapi_same_paths_and_schemas_no_findings() -> None:
    """T-18, AC-08.1: 같으면 finding 이 없다."""
    doc = _api({"/api/records/": ["get", "post"]}, {"Record": ["id", "title"]})
    assert compare_openapi(doc, doc) == []


def test_compare_openapi_endpoint_missing_in_doc_is_finding() -> None:
    """T-18, AC-08.1: 구현에만 있는 엔드포인트는 check 12."""
    documented = _api({"/api/records/": ["get"]}, {})
    generated = _api({"/api/records/": ["get", "post"]}, {})
    findings = compare_openapi(documented, generated)
    assert [(f.check_no, f.target) for f in findings] == [(12, "POST /api/records/")]


def test_compare_openapi_endpoint_missing_in_code_is_finding() -> None:
    """T-18, AC-08.1: 문서에만 있는 엔드포인트도 check 12."""
    documented = _api({"/api/records/": ["get"], "/api/ghosts/": ["get"]}, {})
    generated = _api({"/api/records/": ["get"]}, {})
    findings = compare_openapi(documented, generated)
    assert [(f.check_no, f.target) for f in findings] == [(12, "GET /api/ghosts/")]


def test_compare_openapi_ignores_non_method_keys() -> None:
    """T-18: parameters 같은 경로 수준 키는 메서드가 아니다."""
    documented = _api({"/api/records/": ["get"]}, {})
    generated = _api({"/api/records/": ["get"]}, {})
    generated["paths"]["/api/records/"]["parameters"] = []
    assert compare_openapi(documented, generated) == []


def test_compare_openapi_schema_only_in_code_is_finding() -> None:
    """T-18, AC-08.1: 구현에만 있는 스키마는 finding."""
    findings = compare_openapi(_api({}, {}), _api({}, {"Record": ["id"]}))
    assert len(findings) == 1
    assert findings[0].check_no == 12
    assert "Record" in findings[0].target


def test_compare_openapi_schema_only_in_doc_is_allowed() -> None:
    """T-18: 문서에만 있는 공통 스키마(Error)는 허용."""
    assert compare_openapi(_api({}, {"Error": ["code"]}), _api({}, {})) == []


def test_compare_openapi_schema_property_difference_is_finding() -> None:
    """T-18, AC-08.1: 속성 이름 집합이 다르면 schema Record.필드 finding."""
    documented = _api({}, {"Record": ["id", "title"]})
    generated = _api({}, {"Record": ["id", "title", "score"]})
    findings = compare_openapi(documented, generated)
    assert [(f.check_no, f.target) for f in findings] == [(12, "schema Record.score")]
    removed = compare_openapi(generated, documented)
    assert _targets(removed) == ["schema Record.score"]


# --- parse_schema_sql / render_schema_sql ------------------------------------


SCHEMA_TEXT = f"""-- 주석 줄은 무시한다
{INDEX_SQL};
CREATE TABLE "records_record" (
    id char(32) NOT NULL PRIMARY KEY,
    title varchar(50)
);
CREATE UNIQUE INDEX "records_record_uniq" ON "records_record" (title);
CREATE VIEW records_view AS SELECT id FROM records_record;
CREATE TRIGGER records_trg AFTER INSERT ON records_record BEGIN SELECT 1; END;
"""


def test_parse_schema_sql_reads_types_names_and_normalizes_sql() -> None:
    """T-18, ERD §7: type·name·정규화 sql."""
    entries = parse_schema_sql(SCHEMA_TEXT)
    by_name = {e.name: e for e in entries}
    assert {(e.type, e.name) for e in entries} == {
        ("index", "records_record_title"),
        ("table", "records_record"),
        ("index", "records_record_uniq"),
        ("view", "records_view"),
        ("trigger", "records_trg"),
    }
    table = by_name["records_record"]
    assert "\n" not in table.sql and "  " not in table.sql
    assert not table.sql.endswith(";")
    assert table.sql.startswith("CREATE TABLE")
    assert "주석" not in "".join(e.sql for e in entries)


def test_render_schema_sql_sorts_and_terminates_each_statement() -> None:
    """T-18: (type, name) 정렬, 문마다 sql + ';\\n'."""
    entries = [
        SchemaEntry("table", "b_table", "CREATE TABLE b_table (id int)"),
        SchemaEntry("index", "a_index", "CREATE INDEX a_index ON b_table (id)"),
        SchemaEntry("table", "a_table", "CREATE TABLE a_table (id int)"),
    ]
    assert render_schema_sql(entries) == (
        "CREATE INDEX a_index ON b_table (id);\n"
        "CREATE TABLE a_table (id int);\n"
        "CREATE TABLE b_table (id int);\n"
    )


def test_schema_sql_roundtrip_parse_render_parse() -> None:
    """T-18: parse(render(x)) 는 정규화된 x 와 같다."""
    entries = parse_schema_sql(SCHEMA_TEXT)
    again = parse_schema_sql(render_schema_sql(entries))
    assert sorted(again, key=lambda e: (e.type, e.name)) == sorted(
        entries, key=lambda e: (e.type, e.name)
    )
    assert render_schema_sql(again) == render_schema_sql(entries)


# --- compare_schema ----------------------------------------------------------


def test_compare_schema_equal_ignoring_whitespace_no_findings() -> None:
    """T-18, AC-08.1: 공백만 다른 정의는 같다."""
    a = [SchemaEntry("table", "records_record", TABLE_SQL)]
    b = parse_schema_sql(TABLE_SQL.replace(", ", ",\n    ") + ";")
    assert compare_schema(a, b) == []


def test_compare_schema_missing_in_doc_missing_in_code_and_different() -> None:
    """T-18, AC-08.1: 문서에 없음·구현에 없음·정의 다름 모두 check 12."""
    documented = [
        SchemaEntry("table", "only_doc", "CREATE TABLE only_doc (id int)"),
        SchemaEntry("table", "records_record", TABLE_SQL),
    ]
    actual = [
        SchemaEntry("table", "records_record", TABLE_SQL.replace("varchar(50)", "varchar(80)")),
        SchemaEntry("index", "records_record_title", INDEX_SQL),
    ]
    findings = compare_schema(documented, actual)
    assert all(f.check_no == 12 for f in findings)
    assert sorted(_targets(findings)) == [
        "index records_record_title",
        "table only_doc",
        "table records_record",
    ]


# --- compare_erd_tables ------------------------------------------------------


def test_compare_erd_tables_all_named_in_backticks_no_findings() -> None:
    """T-18, ERD §7: 백틱으로 나온 테이블은 통과."""
    erd = "## 테이블\n`records_record` 와 `core_backup` 설명"
    assert compare_erd_tables(erd, ["records_record", "core_backup"]) == []


def test_compare_erd_tables_missing_or_plain_text_is_finding() -> None:
    """T-18, AC-08.2: 백틱 없이 쓰거나 빠지면 check 12."""
    erd = "records_record 는 백틱이 없다. `core_backup` 만 있다."
    findings = compare_erd_tables(erd, ["records_record", "core_backup", "x_other"])
    assert all(f.check_no == 12 for f in findings)
    assert sorted("records_record" in t or "x_other" in t for t in _targets(findings)) == [
        True,
        True,
    ]
    assert len(findings) == 2


# --- check_ent_trace ---------------------------------------------------------


def _model(app: str, name: str, doc: str) -> ModelInfo:
    return ModelInfo(app=app, name=name, db_table=f"{app}_{name.lower()}", doc=doc)


def test_check_ent_trace_matching_models_no_findings() -> None:
    """T-18, 검사 11: docstring 의 ENT 와 명세가 일치하면 통과 (core 제외)."""
    models = [
        _model("core", "AppInfo", "공통 테이블. ENT 없음."),
        _model("records", "Record", "edu:ENT-02 수강 기록. 관련: FR-03, BR-02."),
        _model("records", "Course", "ENT-01 강좌."),
    ]
    assert check_ent_trace(models, {"ENT-01", "ENT-02"}) == []


def test_check_ent_trace_model_without_ent_is_finding() -> None:
    """T-18, 검사 11: ENT 없는 docstring."""
    findings = check_ent_trace([_model("records", "Record", "설명만 있다.")], set())
    assert [f.check_no for f in findings] == [11]
    assert "Record" in findings[0].target


def test_check_ent_trace_ent_not_in_spec_is_finding() -> None:
    """T-18, 검사 11: 명세에 없는 ENT."""
    findings = check_ent_trace([_model("records", "Record", "ENT-09 기록.")], {"ENT-02"})
    targets = _targets(findings)
    assert all(f.check_no == 11 for f in findings)
    assert any("ENT-09" in t or "Record" in t for t in targets)
    assert any("ENT-02" in t for t in targets)


def test_check_ent_trace_spec_ent_without_model_is_finding() -> None:
    """T-18, 검사 11: 모델이 없는 ENT."""
    models = [_model("records", "Record", "ENT-02 기록.")]
    findings = check_ent_trace(models, {"ENT-02", "ENT-03"})
    assert [f.check_no for f in findings] == [11]
    assert "ENT-03" in findings[0].target


# --- DocSyncReport / check_doc_sync -----------------------------------------


def test_doc_sync_report_verdict_pass_and_fail() -> None:
    """T-18: finding 이 없으면 pass, 있으면 fail."""
    assert DocSyncReport(findings=()).verdict == "pass"
    finding = SyncFinding(check_no=12, target="table x", problem="다름")
    assert DocSyncReport(findings=(finding,)).verdict == "fail"


class FakeBackend:
    def __init__(
        self,
        openapi: Mapping[str, Any],
        schema: list[SchemaEntry],
        models: list[ModelInfo],
    ) -> None:
        self._openapi = openapi
        self._schema = schema
        self._models = models

    def openapi(self) -> Mapping[str, Any]:
        return self._openapi

    def schema(self) -> list[SchemaEntry]:
        return self._schema

    def models(self) -> list[ModelInfo]:
        return self._models


def _fake() -> tuple[BackendInspector, dict[str, str]]:
    api = _api({"/api/records/": ["get"]}, {"Record": ["id"]})
    entries = [SchemaEntry("table", "records_record", TABLE_SQL)]
    models = [_model("records", "Record", "ENT-02 기록.")]
    backend = FakeBackend(api, entries, models)
    docs = {
        "7-swagger.json": json.dumps(api),
        "schema.sql": render_schema_sql(entries),
        "6-erd.md": "`records_record` 테이블",
    }
    return backend, docs


def test_check_doc_sync_all_in_sync_passes() -> None:
    """T-18, AC-08.1: 문서 셋과 구현이 같으면 pass."""
    backend, docs = _fake()
    report = check_doc_sync(backend, docs, {"ENT-02"})
    assert report.findings == ()
    assert report.verdict == "pass"


def test_check_doc_sync_missing_document_is_finding_named_by_document() -> None:
    """T-18, AC-08.2: 문서가 없으면 문서 이름이 target 인 check 12."""
    backend, docs = _fake()
    del docs["schema.sql"]
    report = check_doc_sync(backend, docs, {"ENT-02"})
    assert report.verdict == "fail"
    assert any(f.check_no == 12 and f.target == "schema.sql" for f in report.findings)


def test_check_doc_sync_broken_json_is_finding() -> None:
    """T-18: 깨진 JSON 은 finding (예외가 아니다)."""
    backend, docs = _fake()
    docs["7-swagger.json"] = "{not json"
    report = check_doc_sync(backend, docs, {"ENT-02"})
    assert report.verdict == "fail"
    assert any(f.check_no == 12 and f.target == "7-swagger.json" for f in report.findings)


def test_check_doc_sync_schema_and_erd_drift_fail() -> None:
    """T-18, AC-08.1: 스키마·ERD 가 어긋나면 fail, 서비스는 core 포함 모든 db_table 을 쓴다."""
    backend, docs = _fake()
    docs["schema.sql"] = ""
    docs["6-erd.md"] = "본문에 테이블 없음"
    report = check_doc_sync(backend, docs, {"ENT-02"})
    targets = _targets(list(report.findings))
    assert report.verdict == "fail"
    assert any("records_record" in t for t in targets)
    assert len([f for f in report.findings if f.check_no == 12]) >= 2


def test_check_doc_sync_ent_trace_findings_are_included() -> None:
    """T-18, 검사 11: 명세 ENT 대조 결과가 보고에 들어간다."""
    backend, docs = _fake()
    report = check_doc_sync(backend, docs, {"ENT-02", "ENT-05"})
    assert report.verdict == "fail"
    assert any(f.check_no == 11 and "ENT-05" in f.target for f in report.findings)
