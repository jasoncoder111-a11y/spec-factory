"""T-32 재현 실행 어댑터: 꺼낸 커밋의 코드를 프로젝트의 가상환경으로 검사한다.

관련: T-32, F-11, AC-11.1, PRD §7.2, 7-cli-spec §4 환경 변수 계약. git 은 실제, 도구는 가짜다.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from sf.adapters.git import GitWorkspace
from sf.adapters.replay_gates import ReplayGateTools
from tests.test_t19_gate_backend import FakeInspector, _fake_tools
from tests.test_t23_e2e_gate import FakeRunner, make_project


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """[e2e] python 이 프로젝트 기준 상대 경로인 프로젝트. 가상환경은 커밋하지 않는다."""
    project = tmp_path / "edu-record"
    project.mkdir()
    (project / "backend").mkdir()
    (project / "backend" / "manage.py").write_text("# 백엔드\n", encoding="utf-8")
    (project / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    make_project(project, '\n[e2e]\npython = "e2e/.venv/bin/python"\n')
    for folder in ("backend", "e2e"):
        python = project / folder / ".venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text("#!/bin/sh\n", encoding="utf-8")
    return project


@pytest.fixture
def src(root: Path, tmp_path: Path) -> Path:
    dest = tmp_path / "clean"
    git = GitWorkspace(root)
    git.checkout(dest, git.head())
    return dest


def test_checkout_is_a_clean_repository_at_the_commit(root: Path, src: Path) -> None:
    """꺼낸 폴더는 그 커밋의 git 작업 폴더라 추적 파일 검사(9·15)가 돈다."""
    copy = GitWorkspace(src)
    assert copy.head() == GitWorkspace(root).head()
    assert copy.uncommitted() == ()
    assert not (src / "backend" / ".venv").exists()


def test_static_checks_use_project_tools_on_checked_out_code(
    root: Path, src: Path, tmp_path: Path
) -> None:
    """파이썬은 프로젝트 가상환경의 것, 실행 폴더는 꺼낸 폴더다."""
    calls: list[tuple[list[str], Path]] = []

    def runner(args: list[str], cwd: Path, timeout: float | None) -> Any:
        calls.append((args, cwd))
        return _fake_tools(args, cwd, timeout)

    tools = ReplayGateTools(root, runner, inspect=lambda backend: FakeInspector())
    rows = tools.static_checks(src, tmp_path / "out", (1, 9))
    assert [(r.no, r.verdict) for r in rows] == [(1, "pass"), (9, "pass")]
    assert all(Path(r.output_path).is_file() for r in rows)
    pytest_calls = [(a, c) for a, c in calls if "pytest" in a and "run" in a]
    python = str(root.resolve() / "backend" / ".venv" / "bin" / "python")
    assert [(a[0], c) for a, c in pytest_calls] == [(python, src.resolve() / "backend")]


def test_e2e_runs_checked_out_code_with_project_pythons(
    root: Path, src: Path, tmp_path: Path
) -> None:
    """E2E 파이썬과 앱 서버 파이썬은 프로젝트의 절대 경로로 넘긴다."""
    runner = FakeRunner(src)
    rows = ReplayGateTools(root, e2e_runner=runner, environ={}).e2e(src, tmp_path / "out")
    assert sorted(r.no for r in rows) == [15, 16]
    ((args, cwd, env),) = runner.pytest_calls()
    assert args[0] == str(root.resolve() / "e2e" / ".venv" / "bin" / "python")
    assert cwd == src.resolve()
    assert env["E2E_SERVER_PYTHON"] == str(root.resolve() / "backend" / ".venv" / "bin" / "python")
    assert (tmp_path / "out" / "screenshots" / "sc01.png").is_file()


def test_environment_overrides_project_pythons(root: Path, src: Path, tmp_path: Path) -> None:
    """SF_E2E_PYTHON·E2E_SERVER_PYTHON 이 있으면 그것을 쓴다."""
    runner = FakeRunner(src)
    environ = {"SF_E2E_PYTHON": "/opt/e2e/python", "E2E_SERVER_PYTHON": "/opt/server/python"}
    ReplayGateTools(root, e2e_runner=runner, environ=environ).e2e(src, tmp_path / "out")
    ((args, _, env),) = runner.pytest_calls()
    assert (args[0], env["E2E_SERVER_PYTHON"]) == ("/opt/e2e/python", "/opt/server/python")


def _problems(root: Path, src: Path, e2e: bool, environ: Mapping[str, str]) -> str:
    tools = ReplayGateTools(root, e2e_runner=FakeRunner(src), environ=environ)
    return " / ".join(tools.problems(src, e2e))


def test_problems_only_when_an_environment_is_missing(root: Path, src: Path) -> None:
    """다른 맥북에서 가상환경을 만들지 않았으면 까닭과 만드는 법을 알린다."""
    assert _problems(root, src, True, {}) == ""
    (root / "e2e" / ".venv" / "bin" / "python").unlink()
    assert "E2E 파이썬이 없습니다" in _problems(root, src, True, {})
    assert _problems(root, src, False, {}) == ""
    (root / "backend" / ".venv" / "bin" / "python").unlink()
    assert "requirements/dev.txt" in _problems(root, src, False, {})
