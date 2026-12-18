"""T-20 자체 평가 세트 테스트 (sf bench). 실제 bench/ 대신 임시 폴더의 시험 세트를 쓴다.

관련: T-20, F-12, AC-12.1~12.2, 7-cli-spec §5·§6.
값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.bench import FolderSuite, VmStatProbe, tally
from sf.adapters.store import SqliteBenchRepository, open_store
from sf.production.bench import (
    DEFAULT_TEMPLATE,
    BenchCase,
    CaseResult,
    bench_prompt,
    bench_rows,
    render_results,
)
from sf.production.ports import AgentRun, ModelServerDown
from sf.production.services import BenchPorts, BenchRequest, run_bench

TASK = "safe_div(a, b): b 가 0 이면 None, 아니면 a / b 를 돌려준다."
VISIBLE = "from calc import safe_div\n\n\ndef test_basic():\n    assert safe_div(6, 3) == 2\n"
ANSWER = (
    "from calc import safe_div\n\n\ndef test_zero():\n    assert safe_div(1, 0) is None\n\n\n"
    "def test_negative():\n    assert safe_div(-6, 3) == -2\n"
)
GOOD = "def safe_div(a, b):\n    return None if b == 0 else a / b\n"
HALF = "def safe_div(a, b):\n    return a / b if b else 0\n"
WRONG = "def safe_div(a, b):\n    return 0\n"


def _suite(root: Path) -> Path:
    """패키지 둘: calc(보이는 테스트 있음), calc2(보이는 테스트 없음)."""
    for name, visible in (("calc", VISIBLE), ("calc2", None)):
        pkg = root / name
        (pkg / "starter").mkdir(parents=True)
        (pkg / "answer").mkdir()
        (pkg / "task.md").write_text(TASK, encoding="utf-8")
        (pkg / "starter" / "calc.py").write_text(WRONG, encoding="utf-8")
        if visible:
            (pkg / "starter" / "test_visible.py").write_text(visible, encoding="utf-8")
        (pkg / "answer" / "test_answer.py").write_text(ANSWER, encoding="utf-8")
    (root / "notes").mkdir()  # task.md 없는 폴더는 패키지가 아니다
    return root


class FakeAgent:
    """시도마다 정해 둔 구현을 쓴다. 작업 폴더에 정답이 보이면 실패시킨다 (AC-12.2)."""

    def __init__(self, workspace: Path, codes: list[str], log: list[str]) -> None:
        self.workspace = workspace
        self.codes = codes
        self.log = log

    def run(self, role: str, prompt: str, transcript: Path) -> AgentRun:
        assert not list(self.workspace.rglob("test_answer.py")), "정답이 작업 폴더에 보임"
        self.log.append(prompt)
        code = self.codes.pop(0)
        if code == "down":
            raise ModelServerDown("8081 연결 거부")
        (self.workspace / "calc.py").write_text(code, encoding="utf-8")
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text("ok", encoding="utf-8")
        return AgentRun(True, "ok")


class FakeMemory:
    def start(self) -> None:
        return None

    def stop(self) -> float | None:
        return 13.2


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2027, 1, 20, 1, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=30)
        return self.now


# ---------------------------------------------------------------- 도메인


def test_bench_prompt_fills_task_and_feedback() -> None:
    prompt = bench_prompt(DEFAULT_TEMPLATE, TASK, "")
    assert TASK in prompt and "{task}" not in prompt and "실패 출력" not in prompt
    again = bench_prompt(DEFAULT_TEMPLATE, TASK, "x" * 5000 + "FAILED test_basic")
    assert "FAILED test_basic" in again and "x" * 3001 not in again


def _result(case: tuple[str, str], passed: int, attempts: int, peak: float | None,
            error: str | None = None) -> CaseResult:  # fmt: skip
    model, package = case
    return CaseResult(BenchCase(model, "default", package), passed, 2, attempts, 60.0, peak, error)


def test_bench_rows_group_by_model_and_prompt() -> None:
    """AC-12.1: 조합별 통과율·재시도·소요 시간·최대 메모리."""
    rows = bench_rows([
        _result(("a", "p1"), 2, 1, 13.0), _result(("a", "p2"), 1, 3, 14.5),
        _result(("b", "p1"), 2, 2, None), _result(("b", "p2"), 0, 1, None, "모델 서버 중단"),
    ])  # fmt: skip
    assert [(r.model, r.cases, r.pass_rate, r.retries, r.seconds, r.peak_mem_gb) for r in rows] == [
        ("a", 2, 0.5, 2, 120.0, 14.5),
        ("b", 2, 0.5, 1, 120.0, None),
    ]
    text = render_results("basic", "2027-01-20", rows, [_result(("a", "p1"), 2, 1, 13.0)],
                          {"default": "abc"})  # fmt: skip
    assert "| a | default | 2 | 50% | 2 | 120 | 14.5 |" in text
    assert "| a | default | p1 | 2/2 | 1 | 60.0 |  |" in text


def test_tally_reads_pytest_summary() -> None:
    assert tally("1 failed, 3 passed in 0.1s") == (3, 4)
    assert tally("2 passed, 1 error in 0.1s") == (2, 3)
    assert tally("no tests ran") == (0, 0)


# ---------------------------------------------------------------- 유스케이스 + 실제 pytest


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_store(tmp_path / "factory.db")
    yield connection
    connection.close()


def _bench(conn: sqlite3.Connection, tmp_path: Path, codes: dict[str, list[str]],
           models: tuple[str, ...] = ("m1",)) -> tuple[Any, list[str]]:  # fmt: skip
    log: list[str] = []
    suite = FolderSuite(_suite(tmp_path / "suite"))

    def make_agent(model: str, workspace: Path) -> FakeAgent:
        return FakeAgent(workspace, codes[workspace.parent.name], log)

    ports = BenchPorts(SqliteBenchRepository(conn), suite, make_agent, FakeMemory())
    request = BenchRequest("basic", "RUN-20270120-1", "mac", tmp_path / "work", models,
                           {"default": DEFAULT_TEMPLATE}, 3)  # fmt: skip
    return run_bench(ports, request, Clock()), log


def test_bench_retries_until_visible_tests_pass_then_grades_hidden(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """AC-12.2: 정답은 작업 중 보이지 않고, 채점 때 복사본에서만 돈다."""
    outcome, log = _bench(conn, tmp_path, {"calc": [WRONG, GOOD], "calc2": [HALF]})
    calc, calc2 = outcome.results
    assert (calc.attempts, calc.answer_passed, calc.answer_total, calc.passed) == (2, 2, 2, True)
    assert (calc2.attempts, calc2.answer_passed, calc2.passed) == (1, 1, False)
    assert "FAILED" in log[1] or "failed" in log[1]  # 두 번째 시도에 실패 출력이 붙는다
    assert not list((tmp_path / "work").rglob("work/test_answer.py"))
    assert list((tmp_path / "work").rglob("grade/work/_answer/test_answer.py"))
    row = outcome.rows[0]
    assert (row.pass_rate, row.retries, row.peak_mem_gb) == (0.5, 1, 13.2)
    run = conn.execute("SELECT kind, run_key, verdict FROM run").fetchone()
    assert run == ("bench", "RUN-20270120-1", "fail")


def test_server_down_case_is_recorded_not_graded(conn: sqlite3.Connection, tmp_path: Path) -> None:
    outcome, _ = _bench(conn, tmp_path, {"calc": ["down"], "calc2": [GOOD]})
    assert outcome.results[0].error == "모델 서버 중단: 8081 연결 거부"
    assert outcome.results[1].passed


def test_memory_probe_reports_peak_growth() -> None:
    probe = VmStatProbe(interval=0.01)
    probe.start()
    peak = probe.stop()
    assert peak is None or peak >= 0


# ---------------------------------------------------------------- 명령


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    monkeypatch.chdir(tmp_path)
    bench_root = tmp_path / "bench"
    _suite(bench_root / "suites" / "basic")
    state: dict[str, Any] = {"alive": True, "log": []}
    monkeypatch.setattr(cli, "BENCH_ROOT", bench_root)
    monkeypatch.setattr(cli, "server_alive", lambda url: state["alive"])
    monkeypatch.setattr(cli, "VmStatProbe", FakeMemory)
    monkeypatch.setattr(
        cli, "make_bench_agent", lambda model, workspace: FakeAgent(workspace, [GOOD], state["log"])
    )
    state["root"] = bench_root
    return state


def test_cli_bench_writes_results_table(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["bench", "--models", "llamacpp/a, llamacpp/b"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("sf bench · factory · RUN-")
    assert "[통과] llamacpp/a · default — 통과율 100% (2개), 재시도 0" in out
    assert "최대 메모리 13.2GB" in out
    results = list((world["root"] / "results").glob("*.md"))
    assert len(results) == 1 and "| llamacpp/b | default | 2 | 100% |" in results[0].read_text()


def test_cli_bench_prompts_folder_json(
    world: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    (prompts / "short.md").write_text("구현하라: {task}\n{feedback}", encoding="utf-8")
    assert cli.main(["bench", "--json", "--prompts", str(prompts)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["command"] == "bench"
    assert data["data"]["rows"][0]["prompt"] == "short"
    assert data["data"]["rows"][0]["model"] == "llamacpp/qwen3.6-35b-a3b"
    assert world["log"][0].startswith("구현하라: safe_div")


@pytest.mark.parametrize(
    ("args", "alive", "message"),
    [
        (["bench", "--suite", "없음"], True, "기준 명세 세트가 없습니다"),
        (["bench"], False, "모델 서버가 응답하지 않습니다"),
    ],
)
def test_cli_bench_usage_errors(world: dict[str, Any], capsys: pytest.CaptureFixture[str],
                                args: list[str], alive: bool, message: str) -> None:  # fmt: skip
    world["alive"] = alive
    assert cli.main(args) == 3
    assert message in capsys.readouterr().out


def test_cli_bench_empty_prompts_folder(
    world: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "empty").mkdir()
    assert cli.main(["bench", "--prompts", str(tmp_path / "empty")]) == 3
    assert "프롬프트 파일" in capsys.readouterr().out
