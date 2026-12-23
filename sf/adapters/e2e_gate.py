"""E2E 관문 어댑터: E2EProject 구현 (T-23, PRD §7.2 검사 15 실행·16, 7-cli-spec §4).

git 은 실제 git 을 쓰고, E2E 파이썬 호출(import 확인, 버전, pytest)만 runner 로 한다.
pytest 에는 공장 소켓 가드(`netguard/sitecustomize.py`)를 PYTHONPATH 맨 앞에 붙이고 SF_NET_LOG 를
넘긴다. 프로젝트 E2E 가 이 환경을 앱 서버에 물려주고, 브라우저에서 막은 요청도 같은 파일에 적는다.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path

from sf.adapters.process import ProcessLimitExceeded, run_command, run_in
from sf.adapters.tools import GATE_TIMEOUT
from sf.gate.e2e import E2ERun, blocked_attempts

E2ERunner = Callable[
    [list[str], Path, float | None, Mapping[str, str]], subprocess.CompletedProcess[str]
]

E2E_DIR = "e2e"
CONFTEST = "e2e/conftest.py"
SCENARIO_DOC = "docs/3-user-scenario.md"
SHOTS_DIR = "e2e/screenshots"
DEFAULT_PYTHON = "e2e/.venv/bin/python"
PYTHON_ENV = "SF_E2E_PYTHON"
NET_LOG = "net-blocked.log"
PYTEST_OUT = "pytest.txt"
JUNIT_OUT = "junit.xml"  # 증거 묶음의 E2E 시험 판정 (T-29)
IMPORT_CHECK = "import playwright, pytest"
CHECK_TIMEOUT = 120.0
RUN_RECORDS = ".sf/"  # 공장이 남기는 실행 기록. 커밋하지 않은 변경으로 세지 않는다
INSTALL_HINT = (
    "python3 -m venv e2e/.venv && e2e/.venv/bin/pip install -r e2e/requirements.txt "
    f"(다른 파이썬이면 sf.toml [e2e] python 이나 환경 변수 {PYTHON_ENV})"
)
_COUNT_RE = re.compile(r"(\d+) (passed|failed|errors?)\b")
_FAILED_RE = re.compile(r"^(?:FAILED|ERROR) (\S+?)(?:::|\s|$)", re.MULTILINE)


def guard_dir() -> Path:
    """공장 소켓 가드(sitecustomize.py)가 든 폴더."""
    return Path(__file__).resolve().parent / "netguard"


def _counts(output: str) -> tuple[int, int]:
    """pytest 요약 줄의 (통과, 실패+오류) 수. 마지막 요약 줄을 쓴다."""
    summary = [ln for ln in output.splitlines() if _COUNT_RE.search(ln)]
    found = {kind: int(n) for n, kind in _COUNT_RE.findall(summary[-1])} if summary else {}
    failed = found.get("failed", 0) + found.get("error", 0) + found.get("errors", 0)
    return found.get("passed", 0), failed


def _snapshot(folder: Path) -> dict[Path, int]:
    if not folder.is_dir():
        return {}
    return {p: p.stat().st_mtime_ns for p in folder.rglob("*") if p.is_file()}


class E2EGateTools:
    """대상 프로젝트(root)의 e2e/ 를 네트워크 차단 상태로 돌린다."""

    def __init__(
        self,
        root: Path,
        runner: E2ERunner = run_in,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._root = root.resolve()
        self._run = runner
        self._environ = dict(os.environ if environ is None else environ)

    # ------------------------------------------------------------ 읽기

    def _git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return run_command(["git", "-C", str(self._root), *args])

    def head(self) -> str:
        done = self._git("rev-parse", "HEAD")
        return done.stdout.strip() if done.returncode == 0 else "unknown"

    def scenario_doc(self) -> str:
        path = self._root / SCENARIO_DOC
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def test_files(self) -> Mapping[str, str]:
        folder = self._root / E2E_DIR
        if not folder.is_dir():
            return {}
        return {
            p.relative_to(self._root).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(folder.rglob("test_*.py"))
            if not {".venv", "__pycache__"} & set(p.relative_to(folder).parts)
        }

    # ------------------------------------------------------------ 선행 조건

    def _python(self) -> tuple[str, Path]:
        """(보이는 이름, 실제 경로). SF_E2E_PYTHON → sf.toml [e2e] python → 기본값.

        공통 설정 규칙(sf.toml → SF_* 환경 변수 → 옵션, 뒤가 덮는다)을 따른다.
        """
        from_env = self._environ.get(PYTHON_ENV)
        if from_env:
            return from_env, Path(from_env)
        config = self._root / "sf.toml"
        data = tomllib.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
        configured = data.get("e2e", {}).get("python")
        if configured:
            return str(configured), self._root / str(configured)
        return DEFAULT_PYTHON, self._root / DEFAULT_PYTHON

    def python(self) -> Path:
        """E2E 파이썬의 절대 경로. 가상환경의 파이썬은 심볼릭 링크라 따라가지 않는다 (T-32)."""
        return self._python()[1].absolute()

    def _dirty(self) -> list[str]:
        done = self._git("status", "--porcelain", "--untracked-files=all", "--no-renames")
        if done.returncode != 0:
            return ["git 저장소가 아니거나 git 을 쓸 수 없습니다 — 프로젝트 루트에서 실행하세요"]
        changed = [ln[3:] for ln in done.stdout.splitlines() if ln[3:] and not
                   ln[3:].strip('"').startswith(RUN_RECORDS)]  # fmt: skip
        if not changed:
            return []
        shown = ", ".join(changed[:5]) + (f" 외 {len(changed) - 5}개" if len(changed) > 5 else "")
        return [f"커밋하지 않은 변경이 있습니다: {shown} — 커밋한 뒤 다시 실행하세요"]

    def _python_problems(self) -> list[str]:
        shown, path = self._python()
        if not path.is_file():
            return [f"E2E 파이썬이 없습니다: {shown} — {INSTALL_HINT}"]
        args = [str(path), "-c", IMPORT_CHECK]
        try:
            done = self._run(args, self._root, CHECK_TIMEOUT, self._environ)
        except (OSError, subprocess.TimeoutExpired, ProcessLimitExceeded) as exc:
            return [f"E2E 파이썬을 실행할 수 없습니다: {shown} ({exc})"]
        if done.returncode != 0:
            return [f"E2E 파이썬에서 playwright·pytest 를 불러올 수 없습니다: {shown} — "
                    "pip install -r e2e/requirements.txt"]  # fmt: skip
        return []

    def problems(self) -> tuple[str, ...]:
        found = self._dirty()
        if not (self._root / E2E_DIR).is_dir():
            found.append("e2e/ 폴더가 없습니다 — 프로젝트 템플릿의 e2e/ 를 넣고 커밋하세요")
        elif not (self._root / CONFTEST).is_file():
            found.append("e2e/conftest.py 가 없습니다 — 프로젝트 템플릿에서 가져와 커밋하세요")
        found += self._python_problems()
        return tuple(found)

    # ------------------------------------------------------------ 실행

    def _rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self._root).as_posix()
        except ValueError:
            return str(path)

    def _env(self, net_log: Path) -> dict[str, str]:
        rest = self._environ.get("PYTHONPATH", "")
        paths = [str(guard_dir()), *(p for p in rest.split(os.pathsep) if p)]
        return {**self._environ, "SF_NET_LOG": str(net_log), "PYTHONPATH": os.pathsep.join(paths)}

    def _call(self, args: list[str], env: Mapping[str, str]) -> tuple[int, str]:
        try:
            done = self._run(args, self._root, GATE_TIMEOUT, env)
        except subprocess.TimeoutExpired:
            return -1, f"시간 초과 ({GATE_TIMEOUT:.0f}초): {' '.join(args[:3])}\n"
        except ProcessLimitExceeded as exc:
            return -1, f"{exc}: {' '.join(args[:3])}\n"
        except OSError as exc:
            return -1, f"실행 불가: {exc}\n"
        return done.returncode, done.stdout + done.stderr

    def _failed_files(self, output: str) -> tuple[str, ...]:
        """요약의 FAILED·ERROR 줄의 파일 (프로젝트 기준). rootdir 이 e2e/ 면 앞에 붙인다."""
        found: dict[str, None] = {}
        for name in _FAILED_RE.findall(output):
            nested = f"{E2E_DIR}/{name}"
            is_nested = not name.startswith(f"{E2E_DIR}/") and (self._root / nested).exists()
            found[nested if is_nested else name] = None
        return tuple(found)

    def _keep_screenshots(self, before: Mapping[Path, int], out_dir: Path) -> tuple[str, ...]:
        """이번 실행에 새로 생기거나 바뀐 스크린샷을 out_dir/screenshots/ 로 복사한다."""
        shots = self._root / SHOTS_DIR
        kept = []
        for path, stamp in sorted(_snapshot(shots).items()):
            if before.get(path) == stamp:
                continue
            target = out_dir / "screenshots" / path.relative_to(shots)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            kept.append(self._rel(target))
        return tuple(kept)

    def run(self, out_dir: Path) -> E2ERun:
        out_dir.mkdir(parents=True, exist_ok=True)
        net_log = out_dir / NET_LOG
        net_log.write_text("", encoding="utf-8")
        env = self._env(net_log)
        python = str(self._python()[1])
        version_code, version = self._call([python, "-m", "pytest", "--version"], env)
        before = _snapshot(self._root / SHOTS_DIR)
        args = [python, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                f"--junitxml={(out_dir / JUNIT_OUT).resolve()}", E2E_DIR]  # fmt: skip
        code, output = self._call(args, env)
        output_path = out_dir / PYTEST_OUT
        output_path.write_text(output, encoding="utf-8")
        passed, failed = _counts(output)
        lines = version.strip().splitlines() if version_code == 0 else []
        return E2ERun(
            exit_code=code,
            output_path=self._rel(output_path),
            tool_version=lines[0].strip() if lines else "pytest (버전 모름)",
            tests_passed=passed,
            tests_failed=failed,
            failed_files=self._failed_files(output),
            screenshots=self._keep_screenshots(before, out_dir),
            net_log_path=self._rel(net_log),
            blocked=blocked_attempts(net_log.read_text(encoding="utf-8")),
        )
