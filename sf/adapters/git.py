"""git CLI 어댑터: VersionControl 구현 (T-07, F-01)."""

from __future__ import annotations

from pathlib import Path

from sf.adapters.process import Runner, run_command


class GitCli:
    """로컬 git 저장소를 만들고 전체를 커밋한다. 실패하면 CalledProcessError."""

    def __init__(self, runner: Runner = run_command) -> None:
        self._run = runner

    def _git(self, target: Path, *args: str) -> None:
        self._run(["git", "-C", str(target), *args]).check_returncode()

    def init(self, target: Path) -> None:
        self._git(target, "init", "-q")

    def commit_all(self, target: Path, message: str) -> None:
        self._git(target, "add", "-A")
        self._git(target, "commit", "-q", "-m", message)
