"""관문 도구 어댑터: IssueGate 구현 (T-14 최소판, 아키텍처 §7.1 tools).

T-14 에서는 PRD §7.2 검사 1(테스트)만 돈다. 검사 2~15와 테스트 보호(BR-21)는 T-15 에서 붙인다.
원본 출력은 out_dir/check-<번호>-<이름>.txt 에 남긴다(NFR-06).
"""

from __future__ import annotations

import subprocess  # nosec B404
from pathlib import Path

from sf.adapters.process import FolderRunner, run_in
from sf.production.ports import CheckOutcome, GateOutcome

GATE_TIMEOUT = 1800.0
_PYTHON_CANDIDATES = (Path("backend/.venv/bin/python"), Path(".venv/bin/python"))


def _python(root: Path) -> str:
    """대상 프로젝트의 가상환경 python. 없으면 PATH 의 python3."""
    return next((str(root / p) for p in _PYTHON_CANDIDATES if (root / p).is_file()), "python3")


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


class PytestGate:
    """검사 1: backend/ (없으면 프로젝트 폴더) 에서 pytest -q."""

    def __init__(self, root: Path, runner: FolderRunner = run_in) -> None:
        self._root = root
        self._run = runner

    def _version(self, python: str) -> str:
        try:
            result = self._run([python, "-m", "pytest", "--version"], self._root, 60)
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
        text = (result.stdout + result.stderr).strip()
        return text.split()[-1] if result.returncode == 0 and text else "unknown"

    def check(self, out_dir: Path) -> GateOutcome:
        out_dir.mkdir(parents=True, exist_ok=True)
        output = out_dir / "check-01-tests.txt"
        python = _python(self._root)
        backend = self._root / "backend"
        folder = backend if backend.is_dir() else self._root
        try:
            result = self._run([python, "-m", "pytest", "-q"], folder, GATE_TIMEOUT)
            text, passed = result.stdout + result.stderr, result.returncode == 0
        except subprocess.TimeoutExpired:
            text, passed = f"시간 초과 ({GATE_TIMEOUT:.0f}초)\n", False
        except OSError as exc:
            text, passed = f"pytest 실행 불가: {exc}\n", False
        output.write_text(text, encoding="utf-8")
        verdict = "pass" if passed else "fail"
        version = self._version(python)
        metric = _last_line(text) or None
        check = CheckOutcome(1, "테스트", "pytest", version, verdict, metric, str(output))
        return GateOutcome(passed, (check,))
