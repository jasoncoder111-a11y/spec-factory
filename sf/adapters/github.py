"""gh CLI 어댑터: GitHubRepos 구현 (T-07, AC-01.3, AC-01.4).

인증은 gh CLI 의 키체인 저장을 쓴다. 토큰을 다루지 않는다.
"""

from __future__ import annotations

from pathlib import Path

from sf.adapters.process import Runner, run_command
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
