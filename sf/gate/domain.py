"""검증 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-18: 문서-코드 동기화 검사 (F-08, AC-08.1~08.3, ERD §7, PRD §7.2 검사 11·12, BR-22).
순수 함수만 둔다. 표준 라이브러리 외 의존 없음.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

CHECK_TRACE = 11  # PRD §7.2 검사 11 추적성
CHECK_DOC_SYNC = 12  # PRD §7.2 검사 12 문서 동기화
CORE_APP = "core"  # 공장 템플릿 공통 앱: ENT 추적 대상이 아니다 (ERD 공통 규칙)

HTTP_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})
# 명세 ID 규칙과 같다(sf.spec 의 ID_RE). 앞뒤가 영숫자이면 ID가 아니다.
ENT_RE = re.compile(r"(?<![A-Za-z0-9_-])ENT-\d+(?![0-9A-Za-z_])")
_BACKTICK_RE = re.compile(r"`([^`\n]+)`")
_CREATE_RE = re.compile(
    r"^CREATE\s+(?:UNIQUE\s+|TEMP(?:ORARY)?\s+)?(TABLE|INDEX|VIEW|TRIGGER)\s+"
    r"(?:IF\s+NOT\s+EXISTS\s+)?[\"`\[]?([\w.]+)",
    re.IGNORECASE,
)
_TRIGGER_RE = re.compile(r"^CREATE\s+(?:TEMP(?:ORARY)?\s+)?TRIGGER\b", re.IGNORECASE)
_TRIGGER_END_RE = re.compile(r"\bEND\s*;$", re.IGNORECASE)

Verdict = Literal["pass", "fail"]


@dataclass(frozen=True)
class SyncFinding:
    """동기화 검사에서 찾은 차이 하나 (PRD §7.2 검사 11·12)."""

    check_no: int
    target: str
    problem: str


@dataclass(frozen=True)
class DocSyncReport:
    """문서-코드 동기화 결과. 차이가 하나라도 있으면 fail (F-08, BR-22)."""

    findings: tuple[SyncFinding, ...]

    @property
    def verdict(self) -> Verdict:
        return "fail" if self.findings else "pass"


@dataclass(frozen=True)
class SchemaEntry:
    """sqlite_schema 의 행 하나 (ERD §7 스키마 문서 차이)."""

    type: str
    name: str
    sql: str


@dataclass(frozen=True)
class ModelInfo:
    """생성 시스템 모델 하나의 추적 정보 (ERD §7 ENT 추적)."""

    app: str
    name: str
    db_table: str
    doc: str


def _sync(target: str, problem: str) -> SyncFinding:
    return SyncFinding(check_no=CHECK_DOC_SYNC, target=target, problem=problem)


def _trace(target: str, problem: str) -> SyncFinding:
    return SyncFinding(check_no=CHECK_TRACE, target=target, problem=problem)


# --- OpenAPI (AC-08.1) --------------------------------------------------------


def _endpoints(doc: Mapping[str, Any]) -> set[str]:
    paths = doc.get("paths") or {}
    return {
        f"{method.upper()} {path}"
        for path, item in paths.items()
        for method in (item or {})
        if method.lower() in HTTP_METHODS
    }


def _schemas(doc: Mapping[str, Any]) -> dict[str, set[str]]:
    schemas = (doc.get("components") or {}).get("schemas") or {}
    return {name: set((body or {}).get("properties") or {}) for name, body in schemas.items()}


def compare_openapi(
    documented: Mapping[str, Any], generated: Mapping[str, Any]
) -> list[SyncFinding]:
    """7-swagger.json 과 코드에서 만든 OpenAPI 를 비교한다 (T-18, F-08, AC-08.1, 검사 12).

    엔드포인트(메서드+경로)는 양쪽 차이를, 스키마는 코드에만 있는 것과 속성 이름 차이를 본다.
    문서에만 있는 스키마(공통 Error 등)는 허용한다.
    """
    doc_ends, gen_ends = _endpoints(documented), _endpoints(generated)
    findings = [_sync(e, "문서에 없는 엔드포인트") for e in sorted(gen_ends - doc_ends)]
    findings += [_sync(e, "구현에 없는 엔드포인트") for e in sorted(doc_ends - gen_ends)]
    doc_schemas = _schemas(documented)
    for name, props in sorted(_schemas(generated).items()):
        if name not in doc_schemas:
            findings.append(_sync(f"schema {name}", "문서에 없는 스키마"))
            continue
        for field in sorted(props ^ doc_schemas[name]):
            findings.append(_sync(f"schema {name}.{field}", "스키마 속성이 다름"))
    return findings


# --- schema.sql (ERD §7) -----------------------------------------------------


def normalize_sql(sql: str) -> str:
    """공백·줄바꿈·끝 세미콜론 차이를 없앤다 (ERD §7: 공백만 다른 정의는 같다)."""
    text = " ".join(sql.split())
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    return text.rstrip(";").rstrip()


def _statements(text: str) -> Iterable[str]:
    buffer: list[str] = []
    for line in text.splitlines():
        if not buffer and (not line.strip() or line.strip().startswith("--")):
            continue
        buffer.append(line)
        joined = "\n".join(buffer).strip()
        if not joined.endswith(";"):
            continue
        if _TRIGGER_RE.match(joined) and not _TRIGGER_END_RE.search(joined):
            continue
        yield joined
        buffer = []
    if buffer:
        yield "\n".join(buffer).strip()


def parse_schema_sql(text: str) -> list[SchemaEntry]:
    """docs/schema.sql 을 (type, name, 정규화 sql) 목록으로 읽는다 (T-18, ERD §7).

    `--` 주석 줄은 건너뛴다. 문은 `;` 로 끝나고, 트리거는 `END;` 까지가 한 문이다.
    """
    entries: list[SchemaEntry] = []
    for statement in _statements(text):
        sql = normalize_sql(statement)
        match = _CREATE_RE.match(sql)
        if match:
            entries.append(SchemaEntry(match.group(1).lower(), match.group(2), sql))
    return entries


def render_schema_sql(entries: Iterable[SchemaEntry]) -> str:
    """(type, name) 순으로 정렬해 문마다 한 줄 `sql;` 로 쓴다 (T-18, ERD §7 docs/schema.sql)."""
    ordered = sorted(entries, key=lambda e: (e.type, e.name))
    return "".join(f"{normalize_sql(e.sql)};\n" for e in ordered)


_HASH_SUFFIX_RE = re.compile(r"_[0-9a-f]{8}$")
HASH_PLACEHOLDER = "_HASH"


def _hash_named(entry: SchemaEntry, doc_names: set[str]) -> SchemaEntry:
    """Django 가 붙인 인덱스 이름 끝 해시(_1a2b3c4d)를 문서의 자리표시 _HASH 와 맞춘다.

    문서에 같은 이름의 _HASH 판이 있을 때만 바꾼다 (시범 패키지 확인 8: 해시는 구현에서 정해짐).
    """
    placeholder = _HASH_SUFFIX_RE.sub(HASH_PLACEHOLDER, entry.name)
    if placeholder == entry.name or placeholder not in doc_names:
        return entry
    return SchemaEntry(entry.type, placeholder, entry.sql.replace(entry.name, placeholder))


def compare_schema(
    documented: Iterable[SchemaEntry], actual: Iterable[SchemaEntry]
) -> list[SyncFinding]:
    """docs/schema.sql 과 마이그레이션 결과를 비교한다 (T-18, F-08, AC-08.1, ERD §7, 검사 12)."""
    doc = {(e.type, e.name): normalize_sql(e.sql) for e in documented}
    names = {name for _, name in doc}
    act = {(e.type, e.name): normalize_sql(e.sql) for e in (_hash_named(a, names) for a in actual)}
    findings: list[SyncFinding] = []
    for key in sorted(doc.keys() | act.keys()):
        target = f"{key[0]} {key[1]}"
        if key not in doc:
            findings.append(_sync(target, "schema.sql 에 없음"))
        elif key not in act:
            findings.append(_sync(target, "마이그레이션 결과에 없음"))
        elif doc[key] != act[key]:
            findings.append(_sync(target, "schema.sql 과 정의가 다름"))
    return findings


# --- 6-erd.md (ERD §7, AC-08.2) ----------------------------------------------


def compare_erd_tables(erd_text: str, tables: Iterable[str]) -> list[SyncFinding]:
    """구현의 테이블이 6-erd.md 에 백틱으로 적혀 있는지 본다 (T-18, F-08, AC-08.2, 검사 12)."""
    named = set(_BACKTICK_RE.findall(erd_text))
    return [_sync(f"ERD {t}", "6-erd.md 에 없는 테이블") for t in sorted(set(tables) - named)]


# --- ENT 추적 (ERD §7, 검사 11) ------------------------------------------------


def check_ent_trace(models: Iterable[ModelInfo], spec_ent_ids: set[str]) -> list[SyncFinding]:
    """모델 docstring 의 ENT ID 를 명세 항목과 대조한다 (T-18, ERD §7 ENT 추적, 검사 11).

    core 앱은 공장 템플릿 공통 테이블이라 제외한다.
    실패: ENT 없는 모델, 명세에 없는 ENT, 모델이 없는 명세 ENT.
    """
    findings: list[SyncFinding] = []
    covered: set[str] = set()
    for model in models:
        if model.app == CORE_APP:
            continue
        label = f"model {model.app}.{model.name}"
        ents = set(ENT_RE.findall(model.doc))
        if not ents:
            findings.append(_trace(label, "docstring 에 ENT ID 가 없음"))
        for ent in sorted(ents - spec_ent_ids):
            findings.append(_trace(f"{ent} ({label})", "명세에 없는 ENT"))
        covered |= ents
    for ent in sorted(spec_ent_ids - covered):
        findings.append(_trace(ent, "모델이 없는 ENT"))
    return findings
