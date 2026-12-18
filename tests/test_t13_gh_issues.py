"""T-13 gh CLI 이슈 어댑터 계약 테스트 (가짜 runner, 실제 gh·네트워크 호출 없음).

관련: T-13, F-05, AC-05.1, AC-05.5, 아키텍처 §3.2 (IssueTracker 포트).
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import subprocess

import pytest

from sf.adapters.github import GhCliIssues
from sf.production.ports import TrackerUnavailable

URL = "https://github.com/example-org/edu-record/issues/42"


class FakeRunner:
    """호출 인자를 기록하고 정해진 결과를 돌려주는 runner."""

    def __init__(self, stdout: str = "", returncode: int = 0, error: Exception | None = None):
        self.calls: list[list[str]] = []
        self._stdout = stdout
        self._returncode = returncode
        self._error = error

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if self._error is not None:
            raise self._error
        return subprocess.CompletedProcess(args, self._returncode, self._stdout, "boom")


def test_create_issue_passes_title_body_labels_and_parses_number() -> None:
    """T-13, AC-05.1: gh issue create 인자와 출력 URL 끝 번호."""
    runner = FakeRunner(stdout=URL + "\n")
    number = GhCliIssues(runner).create_issue("제목", "본문 F-05", ["be", "중"])
    assert number == 42
    args = runner.calls[0]
    assert args[:3] == ["gh", "issue", "create"]
    assert args[args.index("--title") + 1] == "제목"
    assert args[args.index("--body") + 1] == "본문 F-05"
    assert args.count("--label") == 2
    assert "be" in args
    assert "중" in args


def test_issue_state_reads_state_json_lowercase() -> None:
    """T-13, AC-05.5: gh issue view <n> --json state 의 OPEN/CLOSED 를 open/closed 로."""
    runner = FakeRunner(stdout='{"state": "CLOSED"}')
    assert GhCliIssues(runner).issue_state(7) == "closed"
    assert runner.calls[0][:4] == ["gh", "issue", "view", "7"]
    assert "--json" in runner.calls[0]
    assert GhCliIssues(FakeRunner(stdout='{"state": "OPEN"}')).issue_state(7) == "open"


def test_close_issue_calls_gh_issue_close() -> None:
    """T-13, AC-05.5: gh issue close <n>."""
    runner = FakeRunner()
    GhCliIssues(runner).close_issue(9)
    assert runner.calls[0][:4] == ["gh", "issue", "close", "9"]


@pytest.mark.parametrize("method", ["create", "state", "close"])
def test_nonzero_exit_raises_tracker_unavailable(method: str) -> None:
    """T-13, AC-05.4: gh 비정상 종료는 TrackerUnavailable."""
    tracker = GhCliIssues(FakeRunner(returncode=1))
    with pytest.raises(TrackerUnavailable):
        if method == "create":
            tracker.create_issue("t", "b", [])
        elif method == "state":
            tracker.issue_state(1)
        else:
            tracker.close_issue(1)


def test_oserror_raises_tracker_unavailable() -> None:
    """T-13, AC-05.4: gh 실행 파일이 없어도(OSError) TrackerUnavailable."""
    tracker = GhCliIssues(FakeRunner(error=FileNotFoundError("gh")))
    with pytest.raises(TrackerUnavailable):
        tracker.create_issue("t", "b", [])
