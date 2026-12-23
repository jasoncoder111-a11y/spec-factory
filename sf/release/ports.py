"""릴리스 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-26: 빌드 묶음의 내려받기(PyPI wheel·python.org 설치 파일), 대상 저장소(git), 공장 DB.
T-27: 빌드 결과 가져오기의 공장 DB 기록(build_result·gate_result·check_result·release.status).
T-28: 묶음 시점 증거 요약에 넣을 승인·관문 조회, 반입 묶음(release_bundle) 기록.
T-29: 증거 묶음의 재료 조회(EvidenceRepository), 릴리스 커밋의 소스와 시험 다시 돌리기.
T-32: 재현 실행의 기록, 납품 커밋 꺼내기, 관문 다시 돌리기.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from sf.release.domain import BuildResult, Component


class DownloadFailed(Exception):
    """wheel 이나 Python 설치 파일을 받지 못했다. 메시지에 도구 출력의 마지막 줄들 (종료 3)."""


class WheelDownloader(Protocol):
    """Windows 대상 wheel 받기 (A-05)."""

    def download(self, requirements: Path, dest: Path, python: str, cache_dir: Path) -> None:
        """requirements(거른 `이름==버전` 목록)의 win_amd64 wheel 을 dest 에 받는다.

        python 은 "x.y.z", cache_dir 는 공장 캐시 루트. 실패하면 DownloadFailed.
        """
        ...


class PythonFetcher(Protocol):
    """Windows 용 Python 설치 파일 받기."""

    def fetch(self, version: str, dest: Path) -> None:
        """dest 에 python-<version>-amd64.exe 를 쓴다. 실패하면 DownloadFailed."""
        ...


class KitSource(Protocol):
    """대상 프로젝트의 git 저장소."""

    def head(self) -> str:
        """HEAD 커밋 해시."""
        ...

    def uncommitted(self) -> tuple[str, ...]:
        """커밋하지 않은 파일(.sf/ 제외)."""
        ...

    def export(self, dest: Path) -> None:
        """HEAD 의 추적 파일을 dest 에 푼다 (git archive HEAD)."""
        ...


@dataclass(frozen=True)
class FinalApprovalRecord:
    """final 승인 한 행 (approval, target_kind=commit)."""

    id: str
    approver: str
    decision: str
    invalidated_at: str | None
    decided_at: str


@dataclass(frozen=True)
class BackendApprovalRecord:
    """유효한 backend 승인 (증거 요약). commit 은 승인한 커밋이라 final 의 커밋보다 앞설 수 있다."""

    approver: str
    decided_at: str
    commit: str


@dataclass(frozen=True)
class GatePass:
    """통과한 관문 한 번 (증거 요약). checks 는 (번호, 이름, 판정)."""

    gate: str
    run: str
    commit: str
    finished_at: str
    checks: tuple[tuple[int, str, str], ...]


@dataclass(frozen=True)
class NewKit:
    """통과한 묶음의 기록 (ERD release·build_kit)."""

    package_id: str
    version: str
    commit: str
    final_approval_id: str
    path: str
    sha256: str
    python: str
    wheel_count: int


@dataclass(frozen=True)
class KitRecord:
    """공장 DB 의 빌드 묶음 한 개와 그 릴리스 (build_kit ⋈ release)."""

    id: str
    path: str
    release_id: str
    version: str
    commit: str
    status: str


@dataclass(frozen=True)
class BuildImport:
    """가져온 빌드 결과의 기록 한 묶음 (run·build_result·gate_result·check_result·release)."""

    kit: KitRecord
    result: BuildResult
    run_key: str
    device: str
    started_at: str
    imported_at: str
    output_path: str  # .sf/runs/<RUN-ID>/build/build-result.json
    status: str  # 기록 뒤 release.status
    smoke: str | None  # 검사 17 판정 (ERD build_result.smoke_verdict)


class ReleaseRepository(Protocol):
    """릴리스 기록. run 은 멈춰도 남고, release·build_kit·sbom_component 는 통과할 때만 쓴다."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def package_id(self, name: str) -> str | None: ...

    def final_approvals(self, commit: str) -> list[FinalApprovalRecord]:
        """이 커밋에 대한 final 결정들, 결정 시각순."""
        ...

    def valid_backend_approval(self) -> BackendApprovalRecord | None:
        """무효가 아닌 마지막 backend 결정이 승인이면 그 기록 (BR-14)."""
        ...

    def last_gate_pass(self, gate: str, commit: str) -> GatePass | None:
        """이 커밋에서 통과한 마지막 관문(backend·e2e)."""
        ...

    def release_exists(self, package_id: str, version: str) -> bool: ...

    def start_build_run(self, run_key: str, device: str, commit: str, started_at: str) -> str: ...

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None: ...

    def add_kit(self, kit: NewKit, components: tuple[Component, ...], created_at: str) -> str:
        """release(kit_created)·build_kit·sbom_component 를 쓰고 build_kit id 를 돌려준다."""
        ...

    def kit_by_sha(self, package_id: str, sha256: str) -> KitRecord | None:
        """이 프로젝트 릴리스의 묶음 중 SHA256SUMS 해시가 같은 것 (BR-19)."""
        ...

    def build_verdicts(self, kit_id: str) -> list[str]:
        """이 묶음에 대해 이미 가져온 build_result 의 gate_verdict 들, 가져온 순."""
        ...

    def add_build_import(self, record: BuildImport) -> str:
        """run(kind=build)·build_result·gate_result(build)·check_result(skipped 제외)를 쓰고,
        통과 결과면 release_bundle 도 쓰고(T-28), release.status 를 바꾼다.
        build_result id 를 돌려준다."""
        ...


# ------------------------------------------------------------------ 증거 묶음 (T-29)


@dataclass(frozen=True)
class TestRun:
    """릴리스 커밋의 backend 시험을 다시 돌린 결과. coverage 는 백분율, 재지 못했으면 None."""

    __test__ = False  # pytest 가 시험 클래스로 모으지 않게 한다

    exit_code: int
    coverage: float | None
    tool_version: str


class ReleaseTests(Protocol):
    """릴리스 커밋의 backend 시험 전체 실행."""

    def run(self, src: Path, out_dir: Path) -> TestRun:
        """src(커밋을 푼 폴더)의 시험을 돌려 out_dir 에 backend.xml(JUnit), backend-output.txt,
        coverage.txt 를 쓴다."""
        ...


class EvidenceSource(Protocol):
    """대상 프로젝트의 git 저장소 (증거 묶음)."""

    def has_commit(self, commit: str) -> bool: ...

    def export(self, dest: Path, ref: str) -> None:
        """ref 의 추적 파일을 dest 에 푼다."""
        ...

    def commits(self, since: str | None, until: str) -> tuple[tuple[str, str, str], ...]:
        """since 다음부터 until 까지의 커밋(병합 제외) (해시, 날짜, 제목), 오래된 순."""
        ...

    def changed_files(self, before: str, after: str) -> tuple[tuple[str, str], ...]:
        """두 커밋 사이에 바뀐 파일 (상태, 경로)."""
        ...


@dataclass(frozen=True)
class ReadyRelease:
    """증거 묶음을 만들 릴리스와 그 빌드 묶음·빌드 결과·반입 묶음."""

    id: str
    version: str
    commit: str
    final_approval_id: str
    pack_path: str | None  # 이미 만든 증거 묶음
    kit_path: str
    kit_sha256: str
    package_sha256: str | None
    bundle: str
    bundle_sha256: str
    build_run: str  # 가져오기의 실행 ID (.sf/runs/<RUN-ID>/build/)


@dataclass(frozen=True)
class PackRecord:
    """이미 만든 증거 묶음과 그 릴리스."""

    id: str
    version: str
    commit: str
    path: str
    sha256: str


@dataclass(frozen=True)
class SpecDocument:
    """공장 DB 가 아는 명세 문서의 마지막 판."""

    kind: str
    version: str
    path: str
    hash: str


@dataclass(frozen=True)
class GateCheckRow:
    """관문 검사 한 줄 (ERD check_result)."""

    no: int
    name: str
    tool: str
    tool_version: str
    verdict: str
    metric: str | None
    output_path: str


@dataclass(frozen=True)
class GateRecord:
    """통과한 관문 한 번과 그 검사들."""

    gate: str
    run: str
    commit: str
    finished_at: str
    checks: tuple[GateCheckRow, ...]


@dataclass(frozen=True)
class NewPack:
    """증거 묶음의 기록 (ERD evidence_pack)."""

    release_id: str
    previous_id: str | None
    path: str
    sha256: str
    summary_path: str


class EvidenceRepository(Protocol):
    """증거 묶음에 넣을 기록. 읽기만 하고 마지막에 evidence_pack 한 행을 쓴다."""

    def package_id(self, name: str) -> str | None: ...

    def ready_release(self, package_id: str) -> ReadyRelease | None:
        """가장 최근의 ready 릴리스."""
        ...

    def pack(self, package_id: str, version: str | None) -> PackRecord | None:
        """version 릴리스의 증거 묶음. None 이면 가장 최근에 만든 것."""
        ...

    def documents(self, package_id: str) -> list[SpecDocument]:
        """종류마다 마지막 판."""
        ...

    def items(self, package_id: str) -> list[tuple[str, str, str, str]]:
        """(ID, 종류, 제목, 내용 해시)."""
        ...

    def links(self, package_id: str) -> list[tuple[str, str]]:
        """항목 사이의 추적 링크 (ID, ID)."""
        ...

    def approvals(self, package_id: str, final_id: str) -> list[dict[str, Any]]:
        """문서 승인, 최종 승인 때의 backend 승인, final 승인. 결정 시각순."""
        ...

    def last_gate(self, gate: str, commit: str) -> GateRecord | None:
        """이 커밋에서 통과한 마지막 관문."""
        ...

    def attempts(self, package_id: str) -> list[dict[str, Any]]:
        """에이전트·사람의 시도. prompt·response 는 파일 경로."""
        ...

    def models(self, package_id: str) -> list[Mapping[str, Any]]:
        """이 프로젝트의 시도에 쓴 모델."""
        ...

    def open_issues(self, package_id: str) -> list[tuple[str, str, str]]:
        """끝나지 않은 이슈 (작업 ID, 제목, 상태)."""
        ...

    def add_pack(self, pack: NewPack, created_at: str) -> str: ...


# ------------------------------------------------------------------ 재현 실행 (T-32)


class ReplayRepository(Protocol):
    """재현 실행의 공장 DB: 증거 묶음 기록 조회와 run(kind=replay)."""

    def package_id(self, name: str) -> str | None: ...

    def pack(self, package_id: str, version: str | None) -> PackRecord | None: ...

    def start_replay_run(self, run_key: str, device: str, commit: str, started_at: str) -> str: ...

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None: ...


class ReplaySource(Protocol):
    """대상 프로젝트의 git 저장소 (재현 실행)."""

    def has_commit(self, commit: str) -> bool: ...

    def checkout(self, dest: Path, commit: str) -> None:
        """dest 에 commit 을 꺼낸 새 git 작업 폴더를 만든다. 원래 저장소는 바꾸지 않는다."""
        ...


class ReplayGates(Protocol):
    """꺼낸 폴더(src)에서 검증 관문을 다시 돌린다. 원본 출력은 out_dir 에."""

    def problems(self, src: Path, e2e: bool) -> tuple[str, ...]:
        """이 장비에 없는 것(가상환경 등)과 갖추는 법. e2e 면 E2E 관문의 선행 조건도 본다."""
        ...

    def static_checks(
        self, src: Path, out_dir: Path, numbers: Sequence[int]
    ) -> tuple[GateCheckRow, ...]:
        """PRD §7.2 검사 중 numbers 를 번호순으로 돈다."""
        ...

    def e2e(self, src: Path, out_dir: Path) -> tuple[GateCheckRow, ...]:
        """E2E 관문(검사 15 실행·16)."""
        ...
