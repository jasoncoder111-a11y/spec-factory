"""gh CLI 어댑터: GitHubRepos(T-07, AC-01.3, AC-01.4)·IssueTracker(T-13, F-05) 구현.

인증은 gh CLI 의 키체인 저장을 쓴다. 토큰을 다루지 않는다.
"""

from __future__ import annotations

import json

# 실행은 process.run_command 가 맡고 여기서는 결과 형식만 쓴다.
import subprocess  # nosec B404
from pathlib import Path

from sf.adapters.process import Runner, run_command
from sf.production.ports import TrackerUnavailable
from sf.spec.ports import GitHubUnavailable


class GhCliGitHub:
    """gh repo create 로 비공개 저장소를 만들고 로컬 폴더를 origin 으로 연결해 올린다."""

    def __init__(self, runner: Runner = run_command) -> None:
        self._run = runner

    def create_private(self, name: str, target: Path) -> str:
        args = [
            "gh", "repo", "create", name,
            "--private", "--source", str(target), "--remote", "origin", "--push",
        ]  # fmt: skip
        try:
            result = self._run(args)
        except OSError as exc:
            raise GitHubUnavailable(f"gh 실행 불가: {exc}") from exc
        if result.returncode != 0:
            raise GitHubUnavailable(result.stderr.strip() or f"gh 종료 코드 {result.returncode}")
        return result.stdout.strip()


class GhCliIssues:
    """gh issue create·view·close 로 현재 저장소의 이슈를 다룬다 (T-13, AC-05.1·05.4·05.5)."""

    def __init__(self, runner: Runner = run_command) -> None:
        self._run = runner

    def _gh(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            result = self._run(["gh", "issue", *args])
        except OSError as exc:
            raise TrackerUnavailable(f"gh 실행 불가: {exc}") from exc
        if result.returncode != 0:
            raise TrackerUnavailable(result.stderr.strip() or f"gh 종료 코드 {result.returncode}")
        return result

    def create_issue(self, title: str, body: str, labels: list[str]) -> int:
        args = ["create", "--title", title, "--body", body]
        for label in labels:
            args += ["--label", label]
        try:
            url = self._gh(args).stdout.strip()
        except TrackerUnavailable as exc:
            if "label" not in str(exc).lower():
                raise
            self._create_labels(labels)
            url = self._gh(args).stdout.strip()
        try:
            return int(url.rstrip("/").rsplit("/", 1)[-1])
        except ValueError as exc:
            raise TrackerUnavailable(f"gh 출력에서 이슈 번호를 읽지 못함: {url}") from exc

    def _create_labels(self, labels: list[str]) -> None:
        """저장소에 없는 라벨을 만든다. --force 라 이미 있어도 실패하지 않는다 (F-05)."""
        for label in labels:
            try:
                result = self._run(["gh", "label", "create", label, "--force"])
            except OSError as exc:
                raise TrackerUnavailable(f"gh 실행 불가: {exc}") from exc
            if result.returncode != 0:
                raise TrackerUnavailable(result.stderr.strip() or f"라벨 생성 실패: {label}")

    def issue_state(self, number: int) -> str:
        result = self._gh(["view", str(number), "--json", "state"])
        try:
            return str(json.loads(result.stdout)["state"]).lower()
        except (ValueError, KeyError) as exc:
            raise TrackerUnavailable(f"gh 출력에서 이슈 상태를 읽지 못함: {number}") from exc

    def close_issue(self, number: int) -> None:
        self._gh(["close", str(number)])
