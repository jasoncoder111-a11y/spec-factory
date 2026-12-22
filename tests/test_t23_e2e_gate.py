"""T-23 E2E 관문 테스트 (sf gate e2e): 판정 규칙, 기록, 어댑터 선행 조건·실행, 명령.

관련: T-23, F-07, F-09, PRD §7.2 검사 15(실행)·16, AC-04.1, BR-11, BR-16, 7-cli-spec §4.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
설계: sf-pilot/t23-design.md. 실제 브라우저·서버·네트워크는 쓰지 않고 가짜 실행기로 대신한다.

구현이 맞춰야 할 인터페이스
===========================

순수 규칙 `sf/gate/e2e.py`
    E2E_CHECKS = (15, 16)
    scenario_ids(doc: str) -> tuple[str, ...]
        3-user-scenario 본문에서 제목 줄(# 로 시작)에 든 `SC-NN` (하위 번호 SC-NN.M 제외),
        처음 나온 순서, 중복 없이.
    scenario_tests(ids: Sequence[str], files: Mapping[str, str]) -> dict[str, tuple[str, ...]]
        files = 프로젝트 기준 경로 → 내용 (e2e/test_*.py). SC 하나에 대응하는 파일 경로들(정렬).
        대응: 파일 이름이 `test_scNN` 으로 시작하거나 내용에 `SC-NN`(뒤에 숫자 아님)이 있음.
        대응이 없으면 빈 튜플. 모든 id 가 키로 들어간다.
    blocked_attempts(log: str) -> tuple[str, ...]
        SF_NET_LOG 내용에서 빈 줄을 뺀 줄들.
    @dataclass(frozen=True) E2ERun:
        exit_code: int            # pytest 종료 코드
        output_path: str          # pytest 출력 파일(프로젝트 기준 경로, 실제로 존재)
        tool_version: str         # 예 "pytest 8.3.0"
        tests_passed: int
        tests_failed: int
        failed_files: tuple[str, ...]   # 실패·오류가 난 테스트 파일(프로젝트 기준)
        screenshots: tuple[str, ...]    # 이번 실행 것만, 보관 폴더로 복사한 뒤의 경로
        net_log_path: str         # SF_NET_LOG 파일(프로젝트 기준, 실제로 존재)
        blocked: tuple[str, ...]  # blocked_attempts(로그)
    @dataclass(frozen=True) ScenarioResult:
        id: str; files: tuple[str, ...]; verdict: Literal["pass", "fail", "missing"]

포트 `sf/gate/ports.py`
    class E2EProject(Protocol):
        def head(self) -> str
        def problems(self) -> tuple[str, ...]   # 선행 조건 미충족 까닭들. 비어 있어야 실행 가능
        def scenario_doc(self) -> str           # docs/3-user-scenario.md 내용
        def test_files(self) -> Mapping[str, str]
        def run(self, out_dir: Path) -> E2ERun  # pytest 실행. out_dir 아래에 기록 보관

유스케이스 `sf/gate/services.py`
    @dataclass(frozen=True) E2EGatePorts(repo: GateRepository, project: E2EProject)
    @dataclass(frozen=True) E2EGateRequest(project_name, run_key, device, out_dir: Path)
    @dataclass(frozen=True) E2EGateOutcome(commit, checks: tuple[GateCheck, ...], verdict,
        exit_code, scenarios: tuple[ScenarioResult, ...], screenshots, blocked, problems)
    run_e2e_gate(ports, request, clock) -> E2EGateOutcome
        problems 가 있으면 아무것도 기록하지 않고 exit_code 3. 아니면 run(kind=gate) 하나,
        gate_result(gate='e2e') 하나, check_result 두 개(15, 16)를 남기고 통과 0, 실패 1.
    SqliteGateRepository.add_e2e_gate(run_id, commit_sha, checks, created_at) -> str  (store.py)

어댑터 `sf/adapters/e2e_gate.py`
    guard_dir() -> Path   # sitecustomize.py 가 든 폴더 (test_t23_netguard.py)
    class E2EGateTools(root: Path, runner: E2ERunner = run_in,
                       environ: Mapping[str, str] | None = None)   # E2EProject 구현
        E2ERunner = Callable[[list[str], Path, float | None, Mapping[str, str]],
                             CompletedProcess[str]]
        git 은 실제 git 을 쓰고, E2E 파이썬 호출(import 확인, pytest)만 runner 로 한다.

명령 `sf/cli/__init__.py`
    `sf gate e2e` (gate 의 target 에 "e2e" 추가), 조립 지점 make_e2e_project(project) -> E2EProject.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.e2e_gate import E2EGateTools, guard_dir
from sf.adapters.store import SqliteGateRepository, open_store
from sf.gate.e2e import (
    E2E_CHECKS,
    E2ERun,
    ScenarioResult,
    blocked_attempts,
    scenario_ids,
    scenario_tests,
)
from sf.gate.services import E2EGatePorts, E2EGateRequest, run_e2e_gate

COMMIT = "feed01" * 6 + "abcd"
NOW = datetime(2027, 2, 3, 4, 0, tzinfo=UTC)
RUN_KEY = "RUN-20270203-1"
SCENARIO_DOC = """# 사용자 시나리오

### **SC-01** 새 비품을 등록한다
1. 등록 화면을 연다. 세부 흐름은 SC-01.2 에서 이어진다.

### **SC-02** 반납을 받는다
2. 반납 처리 (SC-02.1)

### **SC-03** 엑셀로 맞춘다
"""
THREE_FILES = {
    "e2e/test_sc01_register.py": "def test_register(): ...\n",
    "e2e/test_sc02_return.py": "def test_return(): ...\n",
    "e2e/test_sc03_excel.py": "def test_excel(): ...\n",
}


# ---------------------------------------------------------------- 순수 규칙


def test_scenario_ids_reads_headings_only() -> None:
    """T-23, 검사 16: 제목 줄의 SC-NN 만, 본문의 SC-NN.M 참조는 세지 않는다."""
    assert scenario_ids(SCENARIO_DOC) == ("SC-01", "SC-02", "SC-03")
    assert scenario_ids("본문만 SC-09 를 말한다\n") == ()
    assert scenario_ids("## SC-02 가\n## SC-02 다시\n## SC-01\n") == ("SC-02", "SC-01")


def test_scenario_tests_matches_by_file_name_or_content() -> None:
    """T-23, 검사 16: test_scNN*.py 이름 또는 내용의 SC-NN 으로 대응. 없으면 빈 튜플."""
    files = {
        "e2e/test_sc01_register.py": "def test_a(): ...\n",
        "e2e/test_flows.py": '"""SC-02 반납 흐름"""\ndef test_b(): ...\n',
        "e2e/test_other.py": "# SC-020 은 다른 번호\n",
    }
    found = scenario_tests(("SC-01", "SC-02", "SC-03", "SC-20"), files)
    assert found == {
        "SC-01": ("e2e/test_sc01_register.py",),
        "SC-02": ("e2e/test_flows.py",),
        "SC-03": (),
        "SC-20": ("e2e/test_other.py",),
    }


def test_blocked_attempts_drops_blank_lines() -> None:
    """T-23, 검사 15: 로그의 빈 줄은 시도가 아니다."""
    log = "server 192.0.2.1:80\n\n  \nbrowser http://example.invalid/x.js\n"
    assert blocked_attempts(log) == ("server 192.0.2.1:80", "browser http://example.invalid/x.js")
    assert blocked_attempts("") == ()


def test_e2e_checks_are_15_and_16() -> None:
    assert E2E_CHECKS == (15, 16)


# ---------------------------------------------------------------- 유스케이스 (실제 SQLite)


def _run(**changes: Any) -> E2ERun:
    base: dict[str, Any] = {
        "exit_code": 0,
        "output_path": ".sf/runs/RUN-20270203-1/e2e/pytest.txt",
        "tool_version": "pytest 8.3.0",
        "tests_passed": 4,
        "tests_failed": 0,
        "failed_files": (),
        "screenshots": (".sf/runs/RUN-20270203-1/e2e/screenshots/sc01.png",),
        "net_log_path": ".sf/runs/RUN-20270203-1/e2e/net-blocked.log",
        "blocked": (),
    }
    base.update(changes)
    return E2ERun(**base)


class FakeE2EProject:
    def __init__(self, run: E2ERun, files: Mapping[str, str] | None = None,
                 problems: tuple[str, ...] = (), doc: str = SCENARIO_DOC) -> None:  # fmt: skip
        self.result = run
        self._files = THREE_FILES if files is None else files
        self._problems = problems
        self._doc = doc
        self.runs: list[Path] = []

    def head(self) -> str:
        return COMMIT

    def problems(self) -> tuple[str, ...]:
        return self._problems

    def scenario_doc(self) -> str:
        return self._doc

    def test_files(self) -> Mapping[str, str]:
        return self._files

    def run(self, out_dir: Path) -> E2ERun:
        self.runs.append(out_dir)
        return self.result


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_store(tmp_path / "factory.db")
    yield connection
    connection.close()


def _gate(conn: sqlite3.Connection, project: FakeE2EProject, tmp_path: Path) -> Any:
    ports = E2EGatePorts(SqliteGateRepository(conn), project)
    request = E2EGateRequest("edu-record", RUN_KEY, "mac", tmp_path / "out")
    return run_e2e_gate(ports, request, lambda: NOW)


def _verdicts(outcome: Any) -> dict[int, str]:
    return {c.check_no: c.verdict for c in outcome.checks}


def test_gate_pass_records_run_gate_and_two_checks(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-23, BR-11, BR-16: run(gate)·gate_result(e2e, 커밋)·check_result 15·16, output_path."""
    project = FakeE2EProject(_run())
    outcome = _gate(conn, project, tmp_path)
    assert (outcome.verdict, outcome.exit_code, outcome.commit) == ("pass", 0, COMMIT)
    assert project.runs == [tmp_path / "out"]
    assert _verdicts(outcome) == {15: "pass", 16: "pass"}
    run = conn.execute("SELECT kind, run_key, commit_sha, verdict, ended_at FROM run").fetchall()
    assert run == [("gate", RUN_KEY, COMMIT, "pass", NOW.isoformat())]
    gates = conn.execute("SELECT gate, commit_sha, verdict, attempt_id FROM gate_result").fetchall()
    assert gates == [("e2e", COMMIT, "pass", None)]
    rows = conn.execute(
        "SELECT check_no, check_name, tool, tool_version, verdict, metric, output_path "
        "FROM check_result ORDER BY check_no"
    ).fetchall()
    assert [r[0] for r in rows] == [15, 16]
    assert all(r[2] and r[3] and r[6] for r in rows)
    assert rows[1][3] == "pytest 8.3.0" and rows[1][6].endswith("pytest.txt")
    assert rows[0][6].endswith("net-blocked.log")
    assert "SC 3개" in rows[1][5] and "테스트 4개" in rows[1][5]
    assert [s.id for s in outcome.scenarios] == ["SC-01", "SC-02", "SC-03"]
    assert {s.verdict for s in outcome.scenarios} == {"pass"}


def test_gate_failed_pytest_fails_check_16(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """T-23, 검사 16: 테스트가 하나라도 실패하면 16 fail, 그 SC 는 fail, 종료 1."""
    run = _run(exit_code=1, tests_passed=3, tests_failed=1,
               failed_files=("e2e/test_sc02_return.py",))  # fmt: skip
    outcome = _gate(conn, FakeE2EProject(run), tmp_path)
    assert (outcome.verdict, outcome.exit_code) == ("fail", 1)
    assert _verdicts(outcome) == {15: "pass", 16: "fail"}
    by_id = {s.id: s for s in outcome.scenarios}
    assert by_id["SC-02"] == ScenarioResult("SC-02", ("e2e/test_sc02_return.py",), "fail")
    assert by_id["SC-01"].verdict == "pass"
    metric = next(c.metric for c in outcome.checks if c.check_no == 16)
    assert metric is not None and "실패 1" in metric
    assert conn.execute("SELECT verdict FROM gate_result").fetchone() == ("fail",)


def test_gate_pytest_error_without_failed_file_still_fails(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-23: 수집 오류처럼 파일을 못 짚어도 pytest 종료 코드가 0 이 아니면 16 fail."""
    outcome = _gate(conn, FakeE2EProject(_run(exit_code=2, tests_passed=0)), tmp_path)
    assert _verdicts(outcome)[16] == "fail" and outcome.exit_code == 1


def test_gate_scenario_without_test_fails_check_16(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-23, AC-04.1, 검사 16: 테스트 없는 SC 가 있으면 pytest 가 통과해도 16 fail."""
    files = {k: v for k, v in THREE_FILES.items() if "sc03" not in k}
    outcome = _gate(conn, FakeE2EProject(_run(), files), tmp_path)
    assert (outcome.verdict, outcome.exit_code) == ("fail", 1)
    assert _verdicts(outcome) == {15: "pass", 16: "fail"}
    by_id = {s.id: s for s in outcome.scenarios}
    assert by_id["SC-03"] == ScenarioResult("SC-03", (), "missing")
    metric = next(c.metric for c in outcome.checks if c.check_no == 16)
    assert metric is not None and "SC-03" in metric


def test_gate_without_any_scenario_fails_check_16(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """T-23, 검사 16 "모든 SC 통과": 시나리오 문서에 SC 가 하나도 없으면 통과로 보지 않는다."""
    project = FakeE2EProject(_run(), doc="# 사용자 시나리오\n\n아직 없음\n")
    outcome = _gate(conn, project, tmp_path)
    assert _verdicts(outcome)[16] == "fail" and outcome.exit_code == 1
    metric = next(c.metric for c in outcome.checks if c.check_no == 16)
    assert metric is not None and "SC 없음" in metric


def test_gate_without_fresh_screenshot_fails_check_16(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-23, 검사 16: 이번 실행의 스크린샷이 하나도 없으면 16 fail."""
    outcome = _gate(conn, FakeE2EProject(_run(screenshots=())), tmp_path)
    assert (outcome.verdict, outcome.exit_code) == ("fail", 1)
    assert _verdicts(outcome) == {15: "pass", 16: "fail"}
    metric = next(c.metric for c in outcome.checks if c.check_no == 16)
    assert metric is not None and "스크린샷" in metric
    assert outcome.screenshots == ()


def test_gate_blocked_attempt_fails_check_15(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """T-23, 검사 15(실행): 막힌 외부 연결 시도가 한 줄이라도 있으면 15 fail, 16 은 따로."""
    blocked = ("server 192.0.2.1:80", "browser http://example.invalid/a.js")
    outcome = _gate(conn, FakeE2EProject(_run(blocked=blocked)), tmp_path)
    assert (outcome.verdict, outcome.exit_code) == ("fail", 1)
    assert _verdicts(outcome) == {15: "fail", 16: "pass"}
    metric = next(c.metric for c in outcome.checks if c.check_no == 15)
    assert metric == "외부 연결 시도 2건"
    assert outcome.blocked == blocked


def test_gate_clean_run_reports_zero_attempts(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """T-23, 검사 15(실행): 로그가 비면 pass, 시도 0건."""
    outcome = _gate(conn, FakeE2EProject(_run()), tmp_path)
    metric = next(c.metric for c in outcome.checks if c.check_no == 15)
    assert metric is not None and "0" in metric
    assert outcome.blocked == ()


def test_gate_problems_exit_3_and_record_nothing(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """T-23: 선행 조건이 없으면 실행하지 않고 종료 3, DB 에 아무것도 남기지 않는다."""
    project = FakeE2EProject(_run(), problems=("e2e/ 폴더가 없습니다",))
    outcome = _gate(conn, project, tmp_path)
    assert outcome.exit_code == 3 and outcome.problems == ("e2e/ 폴더가 없습니다",)
    assert project.runs == []
    for table in ("run", "gate_result", "check_result"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


def test_gate_records_are_append_only(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """T-23, BR-20: e2e 관문 기록도 지울 수 없다."""
    _gate(conn, FakeE2EProject(_run()), tmp_path)
    with pytest.raises(sqlite3.DatabaseError, match="BR-20"):
        conn.execute("DELETE FROM gate_result")
    with pytest.raises(sqlite3.DatabaseError, match="BR-20"):
        conn.execute("DELETE FROM check_result")


# ---------------------------------------------------------------- 어댑터 (실제 git, 가짜 실행기)

PYTEST_OK = ".... [100%]\n4 passed in 1.20s\n"
PYTEST_FAIL = (
    "..F. [100%]\n=== short test summary info ===\n"
    "FAILED e2e/test_sc02_return.py::test_return - assert 1 == 2\n"
    "1 failed, 3 passed in 2.00s\n"
)
RUN_DIR = ".sf/runs/RUN-20270203-1/e2e"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def make_project(root: Path, toml_extra: str = "") -> Path:
    """커밋까지 끝난 작은 프로젝트: sf.toml, 시나리오 문서, e2e/ 와 가짜 E2E 파이썬 파일."""
    files = {
        "sf.toml": f'[project]\nname = "edu-record"\n{toml_extra}',
        "docs/3-user-scenario.md": SCENARIO_DOC,
        "e2e/conftest.py": "# fixtures\n",
        "tools/py": "#!/bin/sh\n",
        **THREE_FILES,
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "tester")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


class FakeRunner:
    """E2E 파이썬 호출을 대신한다. import 확인(-c), 버전(--version), pytest 실행을 구분한다."""

    def __init__(self, root: Path, **options: Any) -> None:
        self.root = root
        self.import_code: int = options.get("import_code", 0)
        self.pytest_code: int = options.get("pytest_code", 0)
        self.output: str = options.get("output", PYTEST_OK)
        self.shots: tuple[str, ...] = options.get("shots", ("sc01.png",))
        self.net: tuple[str, ...] = options.get("net", ())
        self.calls: list[tuple[list[str], Path, Mapping[str, str]]] = []

    def __call__(self, args: list[str], cwd: Path, timeout: float | None,
                 env: Mapping[str, str]) -> subprocess.CompletedProcess[str]:  # fmt: skip
        self.calls.append((args, cwd, env))
        if "-c" in args:
            return subprocess.CompletedProcess(args, self.import_code, "", "")
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, "pytest 8.3.0\n", "")
        shots = self.root / "e2e" / "screenshots"
        shots.mkdir(parents=True, exist_ok=True)
        for name in self.shots:
            (shots / name).write_bytes(b"png")
        if self.net:
            with Path(env["SF_NET_LOG"]).open("a", encoding="utf-8") as log:
                log.writelines(f"{line}\n" for line in self.net)
        return subprocess.CompletedProcess(args, self.pytest_code, self.output, "")

    def pytest_calls(self) -> list[tuple[list[str], Path, Mapping[str, str]]]:
        return [c for c in self.calls if "-c" not in c[0] and "--version" not in c[0]]


def _tools(
    root: Path, runner: FakeRunner, environ: Mapping[str, str] | None = None
) -> E2EGateTools:
    return E2EGateTools(root, runner, {} if environ is None else environ)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "edu-record"
    project.mkdir()
    return make_project(project, '\n[e2e]\npython = "tools/py"\n')


def test_tools_head_is_current_commit(root: Path) -> None:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
    assert _tools(root, FakeRunner(root)).head() == head.stdout.strip()


def test_tools_ready_project_has_no_problems(root: Path) -> None:
    """T-23: 선행 조건이 모두 맞으면 problems 가 비고, import 확인에 playwright·pytest 를 쓴다."""
    runner = FakeRunner(root)
    assert _tools(root, runner).problems() == ()
    args = next(c[0] for c in runner.calls if "-c" in c[0])
    assert Path(args[0]).resolve() == (root / "tools" / "py").resolve()
    assert "playwright" in args[-1] and "pytest" in args[-1]


def test_tools_missing_e2e_folder(root: Path) -> None:
    """T-23: e2e/ 가 없으면 까닭에 e2e/ 와 다음 할 일이 든다."""
    _git(root, "rm", "-rq", "e2e")
    _git(root, "commit", "-q", "-m", "drop e2e")
    problems = _tools(root, FakeRunner(root)).problems()
    assert problems and any("e2e/" in p for p in problems)


def test_tools_missing_conftest(root: Path) -> None:
    _git(root, "rm", "-q", "e2e/conftest.py")
    _git(root, "commit", "-q", "-m", "drop conftest")
    problems = _tools(root, FakeRunner(root)).problems()
    assert problems and any("conftest.py" in p for p in problems)


def test_tools_missing_python(root: Path) -> None:
    """T-23: E2E 파이썬 파일이 없으면 그 경로를 까닭에 적는다."""
    _git(root, "rm", "-q", "tools/py")
    _git(root, "commit", "-q", "-m", "drop py")
    problems = _tools(root, FakeRunner(root)).problems()
    assert problems and any("tools/py" in p for p in problems)


def test_tools_python_without_playwright(root: Path) -> None:
    """T-23: import playwright, pytest 가 실패하면 playwright 를 까닭에 적는다."""
    problems = _tools(root, FakeRunner(root, import_code=1)).problems()
    assert problems and any("playwright" in p for p in problems)


def test_tools_uncommitted_change_is_refused(root: Path) -> None:
    """T-23: 커밋하지 않은 변경(추적 파일 수정, 새 파일)이 있으면 거부한다."""
    (root / "e2e" / "test_sc01_register.py").write_text("# 고침\n", encoding="utf-8")
    problems = _tools(root, FakeRunner(root)).problems()
    assert problems and any("커밋" in p for p in problems)
    _git(root, "checkout", "--", "e2e/test_sc01_register.py")
    assert _tools(root, FakeRunner(root)).problems() == ()
    (root / "notes.txt").write_text("새 파일\n", encoding="utf-8")
    assert any("커밋" in p for p in _tools(root, FakeRunner(root)).problems())


def test_tools_python_resolution_order(tmp_path: Path) -> None:
    """T-23: SF_E2E_PYTHON → sf.toml [e2e] python → e2e/.venv/bin/python 순서.

    공통 설정 규칙(7-cli-spec §1.3: sf.toml → SF_* → 옵션, 뒤가 덮는다)을 따른다.
    """
    both = make_project(tmp_path / "a", '\n[e2e]\npython = "tools/py"\n')
    only_env = make_project(tmp_path / "b")
    runner_a, runner_b = FakeRunner(both), FakeRunner(only_env)
    env = {"SF_E2E_PYTHON": "/opt/e2e/bin/python"}
    _tools(both, runner_a, {}).problems()
    _tools(only_env, runner_b, env).problems()
    assert Path(runner_a.calls[0][0][0]).resolve() == (both / "tools" / "py").resolve()
    runner_c = FakeRunner(both)
    _tools(both, runner_c, env).problems()
    assert runner_c.calls == [] or runner_c.calls[0][0][0] == "/opt/e2e/bin/python"
    assert runner_b.calls == [] or runner_b.calls[0][0][0] == "/opt/e2e/bin/python"
    problems = _tools(only_env, runner_b, {}).problems()
    assert any("e2e/.venv/bin/python" in p for p in problems)


def test_tools_run_passes_guard_environment(root: Path) -> None:
    """T-23, 설계 1: SF_NET_LOG 는 기록 폴더 안, PYTHONPATH 맨 앞은 가드 폴더, pytest 인자."""
    runner = FakeRunner(root)
    out_dir = root / RUN_DIR
    _tools(root, runner, {"PYTHONPATH": "/keep/me"}).run(out_dir)
    ((args, cwd, env),) = runner.pytest_calls()
    assert Path(args[0]).resolve() == (root / "tools" / "py").resolve()
    assert args[1:3] == ["-m", "pytest"]
    assert "-q" in args and "e2e" in args
    assert args[args.index("-p") + 1] == "no:cacheprovider"
    assert cwd.resolve() in {root.resolve(), (root / "e2e").resolve()}
    assert env["SF_NET_LOG"] == str(out_dir / "net-blocked.log")
    parts = env["PYTHONPATH"].split(os.pathsep)
    assert parts[0] == str(guard_dir()) and "/keep/me" in parts[1:]
    assert (guard_dir() / "sitecustomize.py").is_file()


def test_tools_run_pass_reads_output_and_keeps_screenshots(root: Path) -> None:
    """T-23, 검사 16: 통과 출력 읽기, 스크린샷을 기록 폴더로 복사, 로그 파일이 항상 있음."""
    runner = FakeRunner(root, shots=("sc01.png", "sc02.png"))
    run = _tools(root, runner).run(root / RUN_DIR)
    assert (run.exit_code, run.tests_passed, run.tests_failed) == (0, 4, 0)
    assert run.failed_files == () and run.blocked == ()
    assert run.tool_version.startswith("pytest")
    assert (root / run.output_path).read_text(encoding="utf-8") == PYTEST_OK or (
        PYTEST_OK.strip() in (root / run.output_path).read_text(encoding="utf-8")
    )
    assert sorted(run.screenshots) == [f"{RUN_DIR}/screenshots/sc01.png",
                                       f"{RUN_DIR}/screenshots/sc02.png"]  # fmt: skip
    assert all((root / s).read_bytes() == b"png" for s in run.screenshots)
    assert (root / run.net_log_path).is_file()
    assert (root / run.net_log_path).read_text(encoding="utf-8") == ""


def test_tools_run_failure_names_failed_file(root: Path) -> None:
    runner = FakeRunner(root, pytest_code=1, output=PYTEST_FAIL)
    run = _tools(root, runner).run(root / RUN_DIR)
    assert (run.exit_code, run.tests_passed, run.tests_failed) == (1, 3, 1)
    assert run.failed_files == ("e2e/test_sc02_return.py",)


def test_tools_run_collects_blocked_attempts(root: Path) -> None:
    """T-23, 검사 15(실행): SF_NET_LOG 에 적힌 줄이 blocked 로 올라온다."""
    runner = FakeRunner(root, net=("server 192.0.2.1:80", "browser http://example.invalid/x"))
    run = _tools(root, runner).run(root / RUN_DIR)
    assert run.blocked == ("server 192.0.2.1:80", "browser http://example.invalid/x")


def test_tools_run_ignores_stale_screenshots(root: Path) -> None:
    """T-23, 검사 16: 이전 실행이 남긴 스크린샷은 이번 실행 것으로 세지 않는다."""
    shots = root / "e2e" / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    stale = shots / "old.png"
    stale.write_bytes(b"old")
    os.utime(stale, (1_000_000, 1_000_000))
    runner = FakeRunner(root, shots=())
    assert _tools(root, runner).run(root / RUN_DIR).screenshots == ()
    runner = FakeRunner(root, shots=("new.png",))
    run = _tools(root, runner).run(root / "second")
    assert [Path(s).name for s in run.screenshots] == ["new.png"]


# ---------------------------------------------------------------- 명령


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    project = tmp_path / "work" / "edu-record"
    project.mkdir(parents=True)
    (project / "sf.toml").write_text('[project]\nname = "edu-record"\n', encoding="utf-8")
    monkeypatch.chdir(project)
    state: dict[str, Any] = {"run": _run(), "problems": (), "root": project}
    monkeypatch.setattr(
        cli, "make_e2e_project",
        lambda p: FakeE2EProject(state["run"], problems=state["problems"]),
    )  # fmt: skip
    return state


def test_cli_gate_e2e_pass(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["gate", "e2e"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0].startswith("sf gate e2e · edu-record · RUN-")
    assert lines[1] == f"대상 커밋: {COMMIT[:12]}"
    assert "[통과] 15 " in out and "[통과] 16 " in out
    assert lines[-2] == "검사 2개 중 실패 0개"
    assert lines[-1].startswith("다음:")


def test_cli_gate_e2e_fail_json(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    """T-23, 7-cli-spec §4: 실패 종료 1, --json data 의 commit·checks·scenarios 등."""
    world["run"] = _run(blocked=("server 192.0.2.1:80",), exit_code=1, tests_failed=1,
                        tests_passed=3, failed_files=("e2e/test_sc02_return.py",))  # fmt: skip
    assert cli.main(["gate", "e2e", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["commit"] == COMMIT
    checks = {c["check_no"]: c for c in data["checks"]}
    assert set(checks) == {15, 16}
    assert set(checks[15]) >= {"check_no", "name", "tool", "tool_version", "verdict", "metric",
                               "output"}  # fmt: skip
    assert checks[15]["verdict"] == "fail" and checks[15]["metric"] == "외부 연결 시도 1건"
    assert checks[16]["verdict"] == "fail"
    assert checks[16]["output"].endswith("pytest.txt")
    assert {s["id"]: s["verdict"] for s in data["scenarios"]} == {
        "SC-01": "pass", "SC-02": "fail", "SC-03": "pass"}  # fmt: skip
    assert data["scenarios"][0]["files"] == ["e2e/test_sc01_register.py"]
    assert data["screenshots"] == list(_run().screenshots)
    assert data["blocked"] == ["server 192.0.2.1:80"]


def test_cli_gate_e2e_problems_exit_3(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-23: 선행 조건 미충족은 종료 3, [실패] 줄에 까닭, 마지막 줄 다음:, DB 기록 없음."""
    world["problems"] = ("e2e/ 폴더가 없습니다",)
    assert cli.main(["gate", "e2e"]) == 3
    out = capsys.readouterr().out
    assert "[실패] e2e/ 폴더가 없습니다" in out
    assert [ln for ln in out.splitlines() if ln.strip()][-1].startswith("다음:")


def test_cli_gate_e2e_real_tools_without_e2e_folder_exit_3(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-23: 조립 지점을 바꾸지 않은 실제 어댑터는 e2e/ 없는 프로젝트를 종료 3 으로 거절한다."""
    monkeypatch.undo()
    monkeypatch.setenv("SF_DB", str(world["root"].parent.parent / "state2" / "factory.db"))
    monkeypatch.chdir(world["root"])
    make_project(world["root"])  # e2e/ 는 있지만 .venv 도 SF_E2E_PYTHON 도 없다
    monkeypatch.delenv("SF_E2E_PYTHON", raising=False)
    assert cli.main(["gate", "e2e"]) == 3
    assert "e2e/.venv/bin/python" in capsys.readouterr().out
