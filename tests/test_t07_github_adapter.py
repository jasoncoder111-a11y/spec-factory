"""T-07 gh CLI 어댑터 계약 테스트 (가짜 runner, 실제 gh·네트워크 호출 없음).

관련: T-07, F-01, AC-01.3, AC-01.4.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from sf.adapters.github import GhCliGitHub

from sf.spec.ports import GitHubUnavailable

URL = "https://github.com/example-org/edu-record"


class FakeRunner:
    """호출 인자를 기록하고 정해진 결과를 돌려주는 runner."""

    def __init__(self, returncode: int = 0, error: Exception | None = None) -> None:
        self.calls: list[list[str]] = []
        self._returncode = returncode
        self._error = error

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if self._error is not None:
            raise self._error
        return subprocess.CompletedProcess(args, self._returncode, stdout=URL + "\n", stderr="")


def test_gh_create_private_always_private_regression_flags(tmp_path: Path) -> None:
    """T-07, AC-01.3: gh repo create 에 --private 이 있고 --public 은 없다."""
    runner = FakeRunner()
    GhCliGitHub(runner).create_private("edu-record", tmp_path)
    (args,) = runner.calls
    assert args[:4] == ["gh", "repo", "create", "edu-record"]
    assert "--private" in args
    assert "--public" not in args
    assert "--internal" not in args


def test_gh_create_private_connects_local_source_and_origin(tmp_path: Path) -> None:
    """T-07, AC-01.3: 로컬 폴더(--source)와 원격 origin 으로 연결한다."""
    runner = FakeRunner()
    GhCliGitHub(runner).create_private("edu-record", tmp_path)
    (args,) = runner.calls
    assert args[args.index("--source") + 1] == str(tmp_path)
    assert args[args.index("--remote") + 1] == "origin"


def test_gh_create_private_success_returns_repo_url(tmp_path: Path) -> None:
    """T-07, AC-01.3: 성공하면 저장소 주소(stdout 앞뒤 공백 제거)를 돌려준다."""
    assert GhCliGitHub(FakeRunner()).create_private("edu-record", tmp_path) == URL


def test_gh_create_private_nonzero_exit_raises_unavailable(tmp_path: Path) -> None:
    """T-07, AC-01.4: gh 가 비정상 종료하면 GitHubUnavailable."""
    with pytest.raises(GitHubUnavailable):
        GhCliGitHub(FakeRunner(returncode=1)).create_private("edu-record", tmp_path)


def test_gh_create_private_gh_missing_raises_unavailable(tmp_path: Path) -> None:
    """T-07, AC-01.4: gh 실행 파일이 없으면(FileNotFoundError) GitHubUnavailable."""
    runner = FakeRunner(error=FileNotFoundError("gh"))
    with pytest.raises(GitHubUnavailable):
        GhCliGitHub(runner).create_private("edu-record", tmp_path)
