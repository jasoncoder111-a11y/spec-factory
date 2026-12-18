"""T-13 후속: 저장소에 없는 라벨 때문에 이슈 생성이 실패하지 않게 한다.

관련: T-13, F-05(라벨: 종류·영역·복잡도), AC-05.1. 가짜 runner, 실제 gh 호출 없음.
"""

from __future__ import annotations

import subprocess

import pytest

from sf.adapters.github import GhCliIssues
from sf.production.ports import TrackerUnavailable

URL = "https://github.com/example-org/edu-record/issues/42"
LABEL_ERR = "could not add label: 'be' not found"


class ScriptedRunner:
    """미리 정한 결과를 차례로 돌려주고 호출을 기록한다."""

    def __init__(self, results: list[tuple[int, str, str]]) -> None:
        self.calls: list[list[str]] = []
        self._results = list(results)

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        code, out, err = self._results.pop(0)
        return subprocess.CompletedProcess(args, code, out, err)


def test_missing_label_is_created_then_issue_retried() -> None:
    """T-13, F-05: 라벨 없음 오류면 라벨을 만들고(--force) 한 번 다시 만든다."""
    runner = ScriptedRunner([(1, "", LABEL_ERR), (0, "", ""), (0, "", ""), (0, URL, "")])
    number = GhCliIssues(runner).create_issue("제목", "본문", ["be", "중"])
    assert number == 42
    assert runner.calls[0][:3] == ["gh", "issue", "create"]
    assert runner.calls[1] == ["gh", "label", "create", "be", "--force"]
    assert runner.calls[2] == ["gh", "label", "create", "중", "--force"]
    assert runner.calls[3][:3] == ["gh", "issue", "create"]
    assert len(runner.calls) == 4


def test_other_create_error_is_not_retried() -> None:
    """T-13, AC-05.4: 라벨과 무관한 실패는 다시 시도하지 않고 TrackerUnavailable."""
    runner = ScriptedRunner([(1, "", "HTTP 401: Bad credentials")])
    with pytest.raises(TrackerUnavailable):
        GhCliIssues(runner).create_issue("제목", "본문", ["be"])
    assert len(runner.calls) == 1


def test_label_creation_failure_is_tracker_unavailable() -> None:
    """T-13, AC-05.4: 라벨을 만들지 못하면 TrackerUnavailable (로컬 기록으로 계속)."""
    runner = ScriptedRunner([(1, "", LABEL_ERR), (1, "", "HTTP 403")])
    with pytest.raises(TrackerUnavailable):
        GhCliIssues(runner).create_issue("제목", "본문", ["be"])
