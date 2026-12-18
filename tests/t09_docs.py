"""T-09 테스트가 함께 쓰는 지어낸 명세 패키지 (모든 값은 가짜 고정값).

관련: T-09, F-04, R-01~R-09. 위반 없는 최소 패키지를 주고, 테스트가 일부를 고쳐 위반을 만든다.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

PRD = "2-PRD.md"
DOMAIN = "1-domain-definition.md"
SCENARIO = "3-user-scenario.md"
WIREFRAME = "4-wireframes.md"
ARCH = "5-architecture.md"
ERD = "6-erd.md"
SWAGGER = "7-swagger.json"
PLAN = "8-plan.md"

TECH = "기술: Python 3.15, Django 6.1, SQLite 를 쓴다."

PLAN_HEAD = f"# 지어낸 실행계획\n\n| 항목 | 내용 |\n| --- | --- |\n| 버전 | v0.1 |\n\n{TECH}\n\n"


def task(
    key: str,
    area: str = "be",
    depends: str = "없음",
    related: str = "FR-01, US-01, API-01, ENT-01",
    conditions: int = 1,
) -> str:
    """실행계획 작업 하나(T 줄, 관련 줄, 완료 조건 체크박스 conditions 개)."""
    lines = [
        f"- [ ] {key} 작업 {key}",
        f"  관련: {related} · 의존: {depends} · 영역: {area} · 복잡도: 하",
        *(f"  - [ ] 조건 {n}이 통과한다" for n in range(1, conditions + 1)),
    ]
    return "\n".join(lines) + "\n"


def _swagger() -> dict[str, Any]:
    ok: dict[str, Any] = {
        "description": "정상",
        "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/Student"}},
        },
    }
    return {
        "openapi": "3.0.3",
        "info": {"title": "가짜 API", "version": "1.0.0"},
        "paths": {
            "/students": {
                "get": {
                    "operationId": "API-01",
                    "summary": "학생 목록",
                    "x-req": ["FR-01"],
                    "responses": {"200": ok},
                }
            }
        },
        "components": {
            "schemas": {
                "Student": {
                    "type": "object",
                    "properties": {"student_no": {"type": "string"}, "name": {"type": "string"}},
                }
            }
        },
    }


def dump_swagger(spec: dict[str, Any]) -> str:
    """스웨거를 줄이 나뉜 JSON 으로."""
    return json.dumps(spec, ensure_ascii=False, indent=2) + "\n"


def valid_docs() -> dict[str, str]:
    """위반 없는 문서 8종. 정의는 BR-01 FR-01 US-01 SC-01 WF-01 ENT-01 API-01 T-01."""
    return {
        DOMAIN: (
            "# 지어낸 도메인 정의서\n\n| 항목 | 내용 |\n| --- | --- |\n| 버전 | v0.1 |\n\n"
            "## 1. 규칙\n\n"
            "**BR-01** 학번은 중복될 수 없다\n"
            "- 제약조건: 학번 유일\n- 검증 코드: validate_student_no\n"
            "- 테스트: test_student_no_unique\n"
        ),
        PRD: (
            "# 지어낸 PRD\n\n| 항목 | 내용 |\n| --- | --- |\n| 버전·상태 | v0.1 · 초안 |\n\n"
            f"{TECH}\n\n## 2. 기능\n\n"
            "**FR-01** 학생 등록\n관련: BR-01, US-01\n\n"
            "## 3. 사용자 스토리\n\n"
            "**US-01** 학생 등록 이야기\n- 문장: 담당자로서 등록하고 싶다\n- 체크리스트:\n"
            "  - [ ] 저장하면 목록에 나온다\n"
        ),
        SCENARIO: (
            "# 지어낸 시나리오\n\n| 항목 | 내용 |\n| --- | --- |\n| 버전 | v0.1 |\n\n"
            "**SC-01** 학생 등록 흐름\n관련: US-01\n"
        ),
        WIREFRAME: (
            "# 지어낸 와이어프레임\n\n| 항목 | 내용 |\n| --- | --- |\n| 버전 | v0.1 |\n\n"
            "**WF-01** 학생 목록 화면\n관련: US-01\n\n"
            "## 화면 흐름\n\n```mermaid\nflowchart LR\n  W01[WF-01 목록] --> W01\n```\n"
        ),
        ARCH: (f"# 지어낸 아키텍처\n\n| 항목 | 내용 |\n| --- | --- |\n| 버전 | v0.1 |\n\n{TECH}\n"),
        ERD: (
            "# 지어낸 ERD\n\n| 항목 | 내용 |\n| --- | --- |\n| 버전 | v0.1 |\n\n"
            "**ENT-01** student 학생\n관련: BR-01\n- 컬럼: `student_no`, name\n\n"
            "```mermaid\nerDiagram\n  STUDENT ||--o{ LOAN : has\n"
            "  STUDENT {\n    string student_no\n    string name\n  }\n```\n"
        ),
        SWAGGER: dump_swagger(_swagger()),
        PLAN: PLAN_HEAD + task("T-01"),
    }


def with_swagger(docs: dict[str, str], change: Callable[[dict[str, Any]], None]) -> dict[str, str]:
    """스웨거를 읽어 change 로 고친 복사본."""
    spec = json.loads(docs[SWAGGER])
    change(spec)
    return {**docs, SWAGGER: dump_swagger(spec)}


def replaced(docs: dict[str, str], name: str, old: str, new: str) -> dict[str, str]:
    """name 문서에서 old 를 new 로 바꾼 복사본. old 가 없으면 테스트가 틀린 것이다."""
    assert old in docs[name], f"{name} 에 {old!r} 가 없다"
    return {**docs, name: docs[name].replace(old, new, 1)}


def appended(docs: dict[str, str], name: str, extra: str) -> dict[str, str]:
    """name 문서 끝에 extra 를 붙인 복사본."""
    return {**docs, name: docs[name] + extra}


def line_of(text: str, needle: str, nth: int = 1) -> int:
    """needle 이 든 nth 번째 줄의 1부터 세는 줄 번호."""
    hits = [n for n, line in enumerate(text.splitlines(), start=1) if needle in line]
    assert len(hits) >= nth, f"{needle!r} 가 {nth}번 나오지 않는다"
    return hits[nth - 1]
