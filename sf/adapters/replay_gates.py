"""재현 실행의 관문 어댑터: ReplayGates 구현 (T-32, F-11, PRD §7.2).

코드는 납품 커밋을 꺼낸 폴더(src)의 것을, 가상환경은 대상 프로젝트(root)의 것을 쓴다. 가상환경은
커밋하지 않으므로 꺼낸 폴더에는 없다. 검사는 sf gate 와 같은 어댑터·판정 함수를 쓴다.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from sf.adapters.django_backend import DjangoBackend
from sf.adapters.e2e_gate import PYTHON_ENV, E2EGateTools, E2ERunner
from sf.adapters.process import FolderRunner, run_in
from sf.adapters.tools import Inspect, IssueGateTools
from sf.gate.e2e import judge_e2e, scenario_ids, scenario_tests
from sf.release.ports import GateCheckRow

SERVER_PYTHON_ENV = "E2E_SERVER_PYTHON"  # 프로젝트 e2e/conftest.py 가 앱 서버를 띄울 파이썬
BACKEND_HINT = (
    "backend 가상환경이 없습니다 — python3 -m venv backend/.venv && "
    "backend/.venv/bin/pip install -r backend/requirements/dev.txt"
)


class ReplayGateTools:
    """root 는 가상환경과 sf.toml 을 읽을 대상 프로젝트 폴더."""

    def __init__(
        self,
        root: Path,
        runner: FolderRunner = run_in,
        e2e_runner: E2ERunner = run_in,
        inspect: Inspect = DjangoBackend,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._root = root.resolve()
        self._runner = runner
        self._e2e_runner = e2e_runner
        self._inspect = inspect
        self._environ = dict(os.environ if environ is None else environ)

    def _static(self, src: Path) -> IssueGateTools:
        gate = IssueGateTools(src, (), self._runner, self._inspect)
        gate.sync_scope = "full"  # 납품 커밋은 다 만든 것이다. backend 관문과 같게 차이 0 을 본다
        gate.tools.env_root = self._root
        return gate

    def _e2e(self, src: Path) -> E2EGateTools:
        python = E2EGateTools(self._root, self._e2e_runner, self._environ).python()
        server = self._environ.get(SERVER_PYTHON_ENV) or self._static(src).tools.python()
        environ = {**self._environ, PYTHON_ENV: str(python), SERVER_PYTHON_ENV: server}
        return E2EGateTools(src, self._e2e_runner, environ)

    def problems(self, src: Path, e2e: bool) -> tuple[str, ...]:
        found = () if self._static(src).tools.has_venv() else (BACKEND_HINT,)
        return (*found, *self._e2e(src).problems()) if e2e else found

    def static_checks(
        self, src: Path, out_dir: Path, numbers: Sequence[int]
    ) -> tuple[GateCheckRow, ...]:
        checks = self._static(src).run_checks(out_dir, tuple(numbers))
        return tuple(GateCheckRow(c.check_no, c.name, c.tool, c.tool_version, c.verdict, c.metric,
                                  c.output_path) for c in checks)  # fmt: skip

    def e2e(self, src: Path, out_dir: Path) -> tuple[GateCheckRow, ...]:
        project = self._e2e(src)
        run = project.run(out_dir)
        tests = scenario_tests(scenario_ids(project.scenario_doc()), project.test_files())
        return tuple(GateCheckRow(c.check_no, c.name, c.tool, c.tool_version, c.verdict, c.metric,
                                  c.output_path) for c in judge_e2e(run, tests).checks)  # fmt: skip
