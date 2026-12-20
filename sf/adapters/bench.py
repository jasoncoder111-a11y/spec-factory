"""자체 평가 세트 어댑터: BenchSuite·MemoryProbe 구현 (T-20, F-12, AC-12.1~12.2).

세트 폴더 구조 (bench/suites/<세트>/<패키지>/):
- task.md   에이전트에게 주는 작업 명세
- starter/  시작 코드와 에이전트가 볼 수 있는 테스트 (선택)
- answer/   정답 테스트. 작업 폴더에 넣지 않고, 채점 때 작업 폴더 복사본에만 넣는다
"""

from __future__ import annotations

import re
import shutil
import subprocess  # nosec B404
import sys
import threading
from pathlib import Path

from sf.adapters.process import FolderRunner, ProcessLimitExceeded, run_in
from sf.production.ports import TestTally

TEST_TIMEOUT = 600.0
ANSWER_DIR = "answer"
_COUNT_RE = re.compile(r"(\d+) (passed|failed|error|errors)\b")
_IGNORED = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".venv")


def tally(output: str) -> tuple[int, int]:
    """pytest 요약 줄에서 (통과, 전체)."""
    counts = {"passed": 0, "failed": 0, "error": 0}
    for number, word in _COUNT_RE.findall(output):
        counts["error" if word.startswith("error") else word] += int(number)
    return counts["passed"], sum(counts.values())


class FolderSuite:
    """bench/suites/<세트> 폴더의 기준 명세 세트."""

    def __init__(self, root: Path, opencode_config: Path | None = None,
                 runner: FolderRunner = run_in) -> None:  # fmt: skip
        self._root = root
        self._config = opencode_config
        self._run = runner

    def packages(self) -> list[str]:
        return sorted(p.name for p in self._root.iterdir() if (p / "task.md").is_file())

    def prepare(self, package: str, workspace: Path) -> str:
        source = self._root / package
        if workspace.exists():
            shutil.rmtree(workspace)
        if (source / "starter").is_dir():
            shutil.copytree(source / "starter", workspace, ignore=_IGNORED)
        workspace.mkdir(parents=True, exist_ok=True)
        if self._config is not None and self._config.is_file():
            shutil.copy2(self._config, workspace / "opencode.json")
        self._run(["git", "init", "-q"], workspace, None)
        return (source / "task.md").read_text(encoding="utf-8")

    def _pytest(self, cwd: Path, *args: str) -> TestTally:
        try:
            result = self._run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                *args], cwd, TEST_TIMEOUT)  # fmt: skip
        except subprocess.TimeoutExpired:
            return TestTally(0, 0, f"시간 초과 ({TEST_TIMEOUT:.0f}초)\n")
        except ProcessLimitExceeded as exc:
            return TestTally(0, 0, f"{exc}\n")
        output = result.stdout + result.stderr
        passed, total = tally(output)
        return TestTally(passed, total, output)

    def visible(self, workspace: Path) -> TestTally:
        return self._pytest(workspace)

    def grade(self, package: str, workspace: Path, out_dir: Path) -> TestTally:
        copy = out_dir / "work"
        if copy.exists():
            shutil.rmtree(copy)
        shutil.copytree(workspace, copy, ignore=_IGNORED)
        answer = self._root / package / ANSWER_DIR
        shutil.copytree(answer, copy / "_answer", ignore=_IGNORED)
        result = self._pytest(copy, "_answer")
        (out_dir / "grade.txt").write_text(result.output, encoding="utf-8")
        return result


class VmStatProbe:
    """macOS vm_stat 의 wired 메모리를 주기적으로 재서 시작 대비 최대 증가분(GB)을 낸다.

    모델 서버가 GPU(Metal)에 올린 메모리가 wired 로 잡힌다 (docs/env.md §5 측정 방법).
    """

    def __init__(self, interval: float = 0.5, runner: FolderRunner = run_in) -> None:
        self._interval = interval
        self._run = runner
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._base: int | None = None
        self._peak: int | None = None

    def _wired(self) -> int | None:
        try:
            out = self._run(["vm_stat"], Path.cwd(), 10).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        size = re.search(r"page size of (\d+) bytes", out)
        wired = re.search(r"Pages wired down:\s+(\d+)", out)
        if size is None or wired is None:
            return None
        return int(size.group(1)) * int(wired.group(1))

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            value = self._wired()
            if value is not None and (self._peak is None or value > self._peak):
                self._peak = value

    def start(self) -> None:
        self._base = self._wired()
        self._peak = self._base
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> float | None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        if self._base is None or self._peak is None:
            return None
        return round(max(self._peak - self._base, 0) / 1024**3, 2)
