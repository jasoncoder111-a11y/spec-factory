"""검증 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-18: 생성 시스템 백엔드 조회 포트 (F-08, ERD §7).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from sf.gate.domain import ModelInfo, SchemaEntry


class BackendInspector(Protocol):
    """생성 시스템 백엔드에서 OpenAPI·마이그레이션 스키마·모델 정보를 읽는다 (T-18, ERD §7)."""

    def openapi(self) -> Mapping[str, Any]:
        """코드에서 만든 OpenAPI 문서."""
        ...

    def schema(self) -> list[SchemaEntry]:
        """빈 SQLite 에 마이그레이션을 적용한 뒤의 sqlite_schema 항목."""
        ...

    def models(self) -> list[ModelInfo]:
        """생성 시스템 앱(apps.*) 모델 정보."""
        ...
