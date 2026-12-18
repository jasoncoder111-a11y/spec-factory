"""T-14 어댑터 테스트: OpenCode·git 작업 폴더·관문(검사 1)·gh PR·문서 부분 (가짜 실행기, 실제 git).

관련: T-14, F-06, AC-06.2~06.4, BR-12, NFR-03, AC-07.1. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from sf.adapters.agent import OpenCodeAgent, server_alive
from sf.adapters.git import GitWorkspace
from sf.adapters.github import GhCliPullRequests
from sf.adapters.process import run_in
from sf.adapters.tools import PytestGate
from sf.production.ports import ModelServerDown, TrackerUnavailable
from sf.spec.domain import excerpt
from tests.t09_docs import valid_docs


class Recorder:
    """FolderRunner 가짜: 부른 인자·폴더를 남기고 정해 둔 결과를 낸다."""

    def __init__(self, *results: tuple[int, str, str]) -> None:
        self.calls: list[tuple[list[str], Path, float | None]] = []
        self.results = list(results)

    def __call__(
        self, args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((args, cwd, timeout))
        code, out, err = self.results.pop(0) if self.results else (0, "", "")
        return subprocess.CompletedProcess(args, code, out, err)


# ---------------------------------------------------------------- OpenCode


def test_opencode_runs_one_role_per_call(tmp_path: Path) -> None:
    """AC-06.3: 역할마다 opencode run 을 한 번. 응답 전체는 transcript 에."""
    runner = Recorder((0, "생각 중\n테스트 3개 작성\n", ""))
    agent = OpenCodeAgent(
        tmp_path, "llamacpp/qwen", "http://127.0.0.1:8081", runner, lambda u: True
    )
    result = agent.run("test", "테스트를 써라", tmp_path / "a" / "test-response.md")
    ((args, cwd, timeout),) = runner.calls
    assert args[:4] == ["opencode", "run", "--model", "llamacpp/qwen"]
    assert args[-1] == "테스트를 써라"
    assert (cwd, timeout) == (tmp_path, 3600.0)
    assert (result.ok, result.summary) == (True, "테스트 3개 작성")
    assert "테스트 3개 작성" in (tmp_path / "a" / "test-response.md").read_text(encoding="utf-8")


def test_opencode_failure_and_missing_binary(tmp_path: Path) -> None:
    agent = OpenCodeAgent(tmp_path, "m", "http://127.0.0.1:8081", Recorder((1, "", "err")),
                          lambda u: True)  # fmt: skip
    assert agent.run("implement", "p", tmp_path / "r.md").ok is False

    def missing(
        args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("opencode")

    lost = OpenCodeAgent(tmp_path, "m", "http://127.0.0.1:8081", missing, lambda u: True)
    assert lost.run("test", "p", tmp_path / "r2.md").summary == "opencode 실행 불가"

    def slow(args: list[str], cwd: Path, timeout: float | None) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(args, timeout or 0)

    late = OpenCodeAgent(tmp_path, "m", "http://127.0.0.1:8081", slow, lambda u: True)
    assert late.run("test", "p", tmp_path / "r3.md").summary == "시간 초과"


def test_opencode_server_down_before_or_after_is_model_server_down(tmp_path: Path) -> None:
    """AC-07.1: 서버가 죽어 있거나 실행 중 죽으면 ModelServerDown (재시도 횟수에 넣지 않음)."""
    down = OpenCodeAgent(tmp_path, "m", "http://127.0.0.1:8081", Recorder(), lambda u: False)
    with pytest.raises(ModelServerDown):
        down.run("test", "p", tmp_path / "r.md")
    states = iter([True, False])
    dies = OpenCodeAgent(tmp_path, "m", "http://127.0.0.1:8081", Recorder(),
                         lambda u: next(states))  # fmt: skip
    with pytest.raises(ModelServerDown):
        dies.run("test", "p", tmp_path / "r.md")


def test_opencode_refuses_non_local_server(tmp_path: Path) -> None:
    """NFR-03: 모델 서버는 localhost 만."""
    with pytest.raises(ValueError, match="localhost"):
        OpenCodeAgent(tmp_path, "m", "http://10.0.0.5:8081")


def test_server_alive_false_on_dead_port() -> None:
    assert server_alive("http://127.0.0.1:9") is False


# ---------------------------------------------------------------- git


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          check=True).stdout.strip()  # fmt: skip


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "sf@example.invalid")
    _git(root, "config", "user.name", "sf")
    (root / "a.txt").write_text("a", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def test_workspace_branch_commit_and_resume(repo: Path) -> None:
    """브랜치를 만들고 커밋한다. 다시 시작하면 쌓인 커밋을 버리지 않고 그 브랜치로 간다."""
    ws = GitWorkspace(repo)
    ws.start_branch("feature-11")
    assert ws.commit_all("#11 빈 커밋") is None
    (repo / "t.py").write_text("def test_x(): pass\n", encoding="utf-8")
    sha = ws.commit_all("#11 테스트 작성")
    assert sha == ws.head() == _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    ws.start_branch("feature-11")
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "feature-11"
    assert ws.head() == sha


def test_workspace_does_not_commit_run_logs(repo: Path) -> None:
    """.sf/runs 의 실행 기록은 브랜치에 들어가지 않는다."""
    ws = GitWorkspace(repo)
    (repo / ".sf" / "runs").mkdir(parents=True)
    (repo / ".sf" / "runs" / "log.txt").write_text("x", encoding="utf-8")
    assert ws.commit_all("#1 기록만") is None
    (repo / "b.txt").write_text("b", encoding="utf-8")
    ws.commit_all("#1 파일")
    assert _git(repo, "show", "--name-only", "--format=", "HEAD") == "b.txt"


def test_workspace_push_failure_is_tracker_unavailable(repo: Path) -> None:
    with pytest.raises(TrackerUnavailable):
        GitWorkspace(repo).push("main")


# ---------------------------------------------------------------- 관문 (검사 1)


def test_pytest_gate_records_check_one(tmp_path: Path) -> None:
    """검사 1: backend/ 에서 pytest. 도구 버전과 원본 출력 위치를 남긴다."""
    (tmp_path / "backend").mkdir()
    runner = Recorder((0, "pytest 9.0.2\n", ""), (0, "3 passed in 0.1s\n", ""))
    runner.results = [(0, "3 passed in 0.1s\n", ""), (0, "pytest 9.0.2\n", "")]
    gate = PytestGate(tmp_path, runner).check(tmp_path / "gate")
    assert gate.passed is True
    (check,) = gate.checks
    assert (check.check_no, check.tool, check.tool_version) == (1, "pytest", "9.0.2")
    assert check.metric == "3 passed in 0.1s"
    assert Path(check.output_path).read_text(encoding="utf-8") == "3 passed in 0.1s\n"
    assert runner.calls[0][1] == tmp_path / "backend"


def test_pytest_gate_failure_timeout_and_missing(tmp_path: Path) -> None:
    failed = PytestGate(tmp_path, Recorder((1, "1 failed\n", ""), (1, "", ""))).check(
        tmp_path / "g1"
    )
    assert (failed.passed, failed.failed[0].tool_version) == (False, "unknown")

    def slow(args: list[str], cwd: Path, timeout: float | None) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(args, timeout or 0)

    late = PytestGate(tmp_path, slow).check(tmp_path / "g2")
    assert late.passed is False and "시간 초과" in late.checks[0].metric  # type: ignore[operator]

    def missing(
        args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("python3")

    assert PytestGate(tmp_path, missing).check(tmp_path / "g3").passed is False


def test_pytest_gate_prefers_project_venv(tmp_path: Path) -> None:
    python = tmp_path / "backend" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    runner = Recorder()
    PytestGate(tmp_path, runner).check(tmp_path / "g")
    assert runner.calls[0][0][0] == str(python)


# ---------------------------------------------------------------- gh PR


def test_gh_pr_create_returns_number(tmp_path: Path) -> None:
    """AC-06.4: gh pr create 만 부른다(병합 없음)."""
    runner = Recorder((0, "https://github.com/acme/edu/pull/31\n", ""))
    assert GhCliPullRequests(tmp_path, runner).open_pr("feature-11", "제목", "본문") == 31
    ((args, cwd, _),) = runner.calls
    assert args[:3] == ["gh", "pr", "create"] and "merge" not in args
    assert cwd == tmp_path


@pytest.mark.parametrize("result", [(1, "", "not logged in"), (0, "이상한 출력", "")])
def test_gh_pr_errors_are_tracker_unavailable(tmp_path: Path, result: tuple[int, str, str]) -> None:
    with pytest.raises(TrackerUnavailable):
        GhCliPullRequests(tmp_path, Recorder(result)).open_pr("b", "t", "x")


def test_gh_missing_is_tracker_unavailable(tmp_path: Path) -> None:
    def missing(
        args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("gh")

    with pytest.raises(TrackerUnavailable):
        GhCliPullRequests(tmp_path, missing).open_pr("b", "t", "x")


def test_run_in_uses_folder(tmp_path: Path) -> None:
    assert run_in(["pwd"], tmp_path).stdout.strip() == str(tmp_path.resolve())


# ---------------------------------------------------------------- 문서 부분


def test_excerpt_returns_only_related_blocks() -> None:
    """AC-06.2: 관련 ID 의 정의 블록만. 스웨거 API 는 operation JSON. 없는 ID 는 건너뛴다."""
    text = excerpt(valid_docs(), ["FR-01", "API-01", "NOPE-9"])
    assert "### 2-PRD.md · FR-01" in text
    assert '"operationId": "API-01"' in text
    assert "NOPE-9" not in text
    assert "BR-01" not in text.split("### 7-swagger.json")[0].split("FR-01", 1)[0]
