"""검증 컨텍스트 유스케이스 (아키텍처 §3.2).

T-18: 문서-코드 동기화 검사 (F-08, AC-08.1~08.3, ERD §7, PRD §7.2 검사 11·12, BR-22).
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from sf.gate.domain import (
    CHECK_DOC_SYNC,
    DocSyncReport,
    SyncFinding,
    check_ent_trace,
    compare_erd_tables,
    compare_openapi,
    compare_schema,
    parse_schema_sql,
)
from sf.gate.ports import BackendInspector

SWAGGER_DOC = "7-swagger.json"
SCHEMA_DOC = "schema.sql"
ERD_DOC = "6-erd.md"


def _missing(name: str) -> SyncFinding:
    return SyncFinding(check_no=CHECK_DOC_SYNC, target=name, problem="문서가 없음")


def _check_openapi(backend: BackendInspector, text: str) -> list[SyncFinding]:
    try:
        documented = json.loads(text)
    except json.JSONDecodeError as error:
        return [SyncFinding(CHECK_DOC_SYNC, SWAGGER_DOC, f"JSON 을 읽을 수 없음: {error.msg}")]
    if not isinstance(documented, dict):
        return [SyncFinding(CHECK_DOC_SYNC, SWAGGER_DOC, "JSON 최상위가 객체가 아님")]
    return compare_openapi(documented, backend.openapi())


def check_doc_sync(
    backend: BackendInspector, docs: Mapping[str, str], spec_ent_ids: set[str]
) -> DocSyncReport:
    """문서 셋(스웨거·schema.sql·ERD)과 구현, 명세 ENT 를 대조한다 (T-18, F-08, BR-22).

    docs 는 문서 이름(7-swagger.json·schema.sql·6-erd.md) → 내용. 없는 문서는 그 이름의 finding.
    ERD 는 core 를 포함한 모든 apps 모델의 db_table 을 대조한다 (ERD §7).
    """
    findings: list[SyncFinding] = []
    swagger = docs.get(SWAGGER_DOC)
    if swagger is None:
        findings.append(_missing(SWAGGER_DOC))
    else:
        findings += _check_openapi(backend, swagger)
    schema = docs.get(SCHEMA_DOC)
    if schema is None:
        findings.append(_missing(SCHEMA_DOC))
    else:
        findings += compare_schema(parse_schema_sql(schema), backend.schema())
    erd = docs.get(ERD_DOC)
    if erd is None:
        findings.append(_missing(ERD_DOC))
    else:
        findings += compare_erd_tables(erd, [m.db_table for m in backend.models()])
    findings += check_ent_trace(backend.models(), spec_ent_ids)
    return DocSyncReport(findings=tuple(findings))
