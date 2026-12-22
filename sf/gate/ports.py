"""검증 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-18: 생성 시스템 백엔드 조회 포트 (F-08, ERD §7).
T-19: 백엔드 마감 관문 포트 (F-07, AC-09.7).
T-23: E2E 관문 포트 (F-07, F-09, PRD §7.2 검사 15 실행·16).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Protocol

from sf.gate.backend import BackendChecks, GateCheck
from sf.gate.domain import ModelInfo, SchemaEntry
from sf.gate.e2e import E2ERun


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


# ---------------------------------------------------------------- T-19 백엔드 마감 관문


class ReviewerUnavailable(Exception):
    """검토 모델 서버에 연결할 수 없다. 관문 판정에는 영향이 없다 (AC-09.7)."""


class Reviewer(Protocol):
    """검토 모델 (구현에 쓰지 않은 모델, BR-06). name 은 기록에 남는 모델 이름."""

    @property
    def name(self) -> str: ...

    def ask(self, prompt: str, max_tokens: int) -> str:
        """질문 하나에 답 본문. 서버가 없으면 ReviewerUnavailable."""
        ...


class BackendProject(Protocol):
    """생성 시스템 저장소: 마감 관문 검사, 현재 커밋, 검토할 코드, OpenAPI, 파일 쓰기 (T-19)."""

    def head(self) -> str:
        """현재 커밋 해시."""
        ...

    def check(self, out_dir: Path) -> BackendChecks:
        """PRD §7.2 마감 관문 검사(1·5·7·8·10·12·14). 원본 출력은 out_dir 에."""
        ...

    def sources(self) -> dict[str, str]:
        """검토 모델이 읽을 업무 코드 (backend 기준 경로 → 내용, 마이그레이션·테스트 제외)."""
        ...

    def openapi(self) -> Mapping[str, Any]:
        """구현에서 다시 뽑은 OpenAPI."""
        ...

    def write(self, rel_path: str, text: str) -> str:
        """프로젝트 기준 경로에 쓰고 그 경로를 돌려준다."""
        ...


class GateRepository(Protocol):
    """관문 기록 저장소 (ERD run·gate_result·check_result). 어댑터가 트랜잭션을 준다."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def start_gate_run(self, run_key: str, device: str, commit_sha: str, started_at: str) -> str:
        """run(kind=gate) 을 만들고 id 를 돌려준다."""
        ...

    def add_backend_gate(self, run_id: str, commit_sha: str, result: BackendChecks,
                         created_at: str) -> str:  # fmt: skip
        """gate_result(gate=backend) 와 check_result 를 남기고 gate_result id 를 돌려준다."""
        ...

    def add_e2e_gate(self, run_id: str, commit_sha: str, checks: Sequence[GateCheck],
                     created_at: str) -> str:  # fmt: skip
        """gate_result(gate=e2e) 와 check_result 를 남기고 gate_result id 를 돌려준다 (T-23)."""
        ...

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None: ...


# ---------------------------------------------------------------- T-23 E2E 관문


class E2EProject(Protocol):
    """생성 시스템 저장소의 E2E: 선행 조건, 현재 커밋, 시나리오 문서, E2E 테스트, 실행."""

    def head(self) -> str:
        """현재 커밋 해시."""
        ...

    def problems(self) -> tuple[str, ...]:
        """선행 조건 미충족 까닭들(다음 할 일 포함). 비어 있어야 실행할 수 있다."""
        ...

    def scenario_doc(self) -> str:
        """docs/3-user-scenario.md 내용."""
        ...

    def test_files(self) -> Mapping[str, str]:
        """E2E 테스트 파일 (프로젝트 기준 경로 e2e/test_*.py → 내용)."""
        ...

    def run(self, out_dir: Path) -> E2ERun:
        """E2E 를 네트워크 차단 상태로 돌리고 out_dir 아래에 출력·차단 기록·스크린샷을 남긴다."""
        ...
