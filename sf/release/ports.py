"""릴리스 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-26: 빌드 묶음의 내려받기(PyPI wheel·python.org 설치 파일), 대상 저장소(git), 공장 DB.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sf.release.domain import Component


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


class ReleaseRepository(Protocol):
    """릴리스 기록. run 은 멈춰도 남고, release·build_kit·sbom_component 는 통과할 때만 쓴다."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def package_id(self, name: str) -> str | None: ...

    def final_approvals(self, commit: str) -> list[FinalApprovalRecord]:
        """이 커밋에 대한 final 결정들, 결정 시각순."""
        ...

    def release_exists(self, package_id: str, version: str) -> bool: ...

    def start_build_run(self, run_key: str, device: str, commit: str, started_at: str) -> str: ...

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None: ...

    def add_kit(self, kit: NewKit, components: tuple[Component, ...], created_at: str) -> str:
        """release(kit_created)·build_kit·sbom_component 를 쓰고 build_kit id 를 돌려준다."""
        ...
