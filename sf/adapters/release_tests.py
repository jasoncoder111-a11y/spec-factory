"""릴리스 커밋의 backend 시험을 다시 돌리는 어댑터: ReleaseTests 구현 (T-29, F-10).

파이썬은 프로젝트 가상환경의 것을 쓰고, 코드는 커밋을 푼 폴더의 것을 쓴다. 그래서 작업 폴더에
커밋하지 않은 변경이 있어도 판정은 릴리스 커밋의 것이다.
"""

from __future__ import annotations

from pathlib import Path

from sf.adapters.process import FolderRunner, run_in
from sf.adapters.tools import IssueGateTools
from sf.gate.scans import coverage_total
from sf.release.ports import TestRun


class BackendReleaseTests:
    """root 는 가상환경을 찾을 대상 프로젝트 폴더."""

    def __init__(self, root: Path, runner: FolderRunner = run_in) -> None:
        self._tools = IssueGateTools(root, (), runner).tools

    def run(self, src: Path, out_dir: Path) -> TestRun:
        tools, backend = self._tools, src / "backend"
        python = [tools.python(), "-m"]
        junit = f"--junitxml={(out_dir / 'backend.xml').resolve()}"
        tests = tools.exec([*python, "coverage", "run", "-m", "pytest", "-q", "-p",
                            "no:cacheprovider", junit], backend)  # fmt: skip
        report = tools.exec([*python, "coverage", "report"], backend)
        (out_dir / "backend-output.txt").write_text(tests.text, encoding="utf-8")
        (out_dir / "coverage.txt").write_text(report.text, encoding="utf-8")
        return TestRun(
            -1 if tests.code is None else tests.code,
            coverage_total(report.text) if report.code == 0 else None,
            f"pytest {tools.module_version('pytest')}",
        )
