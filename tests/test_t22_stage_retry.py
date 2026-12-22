"""T-22 재시도 상한은 단계(테스트 작성·구현)마다 따로 센다.

관련: T-22, BR-10, 도메인정의서 §4.1, BR-23, 7-cli-spec §4.
배경: 지금은 테스트·구현 실패 합계를 한 상한(기본 3)과 견준다. 그래서 테스트 작성이 두 번
실패하면 구현은 한 번만 해 볼 수 있다 (시범 T-07 재실행에서 실제로 일어났다). 사람이 정한 새
규칙은 단계마다 따로 기본 3회다. 이슈에 저장하는 retry_count 는 두 단계 실패 합계 그대로다.
가짜 에이전트·관문과 실제 SQLite 를 쓴다. 값은 모두 지어낸 고정값이다.
구현 없이 먼저 작성한 테스트다.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from sf.adapters.store import SqliteRunRepository
from sf.cli.run import _attempt_rows
from sf.production.ports import AgentRun
from sf.production.services import RunOutcome, run_issue
from tests import test_t14_run as base


@pytest.fixture(autouse=True)
def _close_connections() -> Iterator[None]:
    yield
    while base._OPEN:
        base._OPEN.pop().close()


@dataclass
class ScriptedAgent:
    """역할마다 정해 둔 성공 여부를 차례로 낸다. 목록이 다 쓰이면 마지막 값을 되풀이한다."""

    script: dict[str, Sequence[bool]]
    calls: list[str] = field(default_factory=list)

    def run(self, role: str, prompt: str, transcript: Path) -> AgentRun:
        done = self.calls.count(role)
        self.calls.append(role)
        values = self.script.get(role, (True,))
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text(f"{role} 응답", encoding="utf-8")
        return AgentRun(ok=values[min(done, len(values) - 1)], summary=f"{role} 끝")


def _run(
    tmp_path: Path,
    tests: Sequence[bool],
    gate: Sequence[bool],
    **request: object,
) -> tuple[base.World, RunOutcome, ScriptedAgent]:
    agent = ScriptedAgent({"test": tests})
    world = base._world(tmp_path, list(gate), agent=agent)
    outcome = run_issue(world.ports(), base._request(tmp_path, None, **request), base._clock)
    return world, outcome, agent


def _seed_attempts(
    world: base.World, rows: Sequence[tuple[str, str]], state: str, retry: int
) -> None:
    """저장소에 지난 시도를 심는다 (role, outcome). 이슈 #11 은 주어진 상태·실패 합계."""
    repo = SqliteRunRepository(world.conn)
    profile = repo.profile_id(base.PROFILE, base.NOW.isoformat())
    for seq, (role, outcome) in enumerate(rows, start=1):
        world.conn.execute(
            "INSERT INTO attempt (id, created_at, issue_id, seq, role, author, model_profile_id,"
            " outcome, counted, started_at) VALUES (?, ?, 'i1', ?, ?, 'agent', ?, ?, 1, ?)",
            (f"old{seq}", base.NOW.isoformat(), seq, role, profile, outcome, base.NOW.isoformat()),
        )
    world.conn.execute(
        "UPDATE issue SET state=?, retry_count=?, branch='feature-11' WHERE id='i1'",
        (state, retry),
    )
    world.conn.commit()


def test_stage_retry_test_failures_do_not_shrink_implement_limit(tmp_path: Path) -> None:
    """T-22, BR-10: 테스트 실패 2 → 통과 → 구현 실패 2 → 통과. 구현은 3번 시도해 검토까지 간다."""
    world, outcome, agent = _run(tmp_path, tests=[False, False, True], gate=[False, False, True])
    assert outcome.verdict == "pass"
    assert agent.calls == ["test", "test", "test", "implement", "implement", "implement"]
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("review", 4)]
    assert len(world.pulls.opened) == 1


def test_stage_retry_test_failures_at_limit_skip_implement(tmp_path: Path) -> None:
    """T-22, BR-10: 테스트 작성 실패가 상한(3)에 이르면 구현을 시도하지 않고 사람 필요."""
    world, outcome, agent = _run(tmp_path, tests=[False], gate=[True])
    assert outcome.verdict == "needs_human"
    assert agent.calls == ["test", "test", "test"]
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("needs_human", 3)]
    assert world.rows("SELECT COUNT(*) FROM attempt WHERE role='implement'") == [(0,)]
    assert world.pulls.opened == []


def test_stage_retry_implement_failures_at_limit_need_human(tmp_path: Path) -> None:
    """T-22, BR-10: 테스트 통과 뒤 구현 실패 3 이면 사람 필요, retry_count 는 3."""
    world, outcome, agent = _run(tmp_path, tests=[True], gate=[False])
    assert outcome.verdict == "needs_human"
    assert agent.calls == ["test", "implement", "implement", "implement"]
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("needs_human", 3)]


def test_stage_retry_count_is_sum_of_both_stages(tmp_path: Path) -> None:
    """T-22, BR-10: 테스트 실패 2 뒤 구현 실패 3 이면 사람 필요, 저장 retry_count 는 합계 5."""
    world, outcome, agent = _run(tmp_path, tests=[False, False, True], gate=[False])
    assert outcome.verdict == "needs_human"
    assert agent.calls.count("implement") == 3
    assert outcome.retries == 5
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("needs_human", 5)]


def test_stage_retry_resume_continues_implement_count(tmp_path: Path) -> None:
    """T-22, BR-10: 이어서 하기. 저장소에 구현 실패 2가 있으면 한 번 더 실패해 사람 필요."""
    agent = ScriptedAgent({})
    world = base._world(tmp_path, [False], agent=agent)
    old = [("test", "pass"), ("implement", "fail"), ("implement", "fail")]
    _seed_attempts(world, old, "in_progress", 2)
    outcome = run_issue(world.ports(), base._request(tmp_path), base._clock)
    assert outcome.verdict == "needs_human"
    assert agent.calls == ["implement"]
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("needs_human", 3)]


def test_stage_retry_resume_counts_stages_separately(tmp_path: Path) -> None:
    """T-22, BR-10: 이어서 하기. 지난 테스트 실패 2 + 구현 실패 2 여도 구현은 한 번 더 해 본다."""
    agent = ScriptedAgent({})
    world = base._world(tmp_path, [False], agent=agent)
    old = [("test", "fail"), ("test", "fail"), ("test", "pass"),
           ("implement", "fail"), ("implement", "fail")]  # fmt: skip
    _seed_attempts(world, old, "in_progress", 4)
    outcome = run_issue(world.ports(), base._request(tmp_path), base._clock)
    assert outcome.verdict == "needs_human"
    assert agent.calls == ["implement"]
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("needs_human", 5)]


def test_stage_retry_resume_from_needs_human_starts_from_zero(tmp_path: Path) -> None:
    """T-22, BR-23, §4.1: 사람 필요에서 다시 돌리면 두 단계 모두 0부터 센다."""
    agent = ScriptedAgent({})
    world = base._world(tmp_path, [False], agent=agent)
    old = [("test", "fail"), ("test", "fail"), ("test", "pass"),
           ("implement", "fail"), ("implement", "fail"), ("implement", "fail")]  # fmt: skip
    _seed_attempts(world, old, "needs_human", 5)
    outcome = run_issue(world.ports(), base._request(tmp_path, number=11), base._clock)
    assert outcome.verdict == "needs_human"
    assert agent.calls == ["implement", "implement", "implement"]
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("needs_human", 3)]


def test_stage_retry_attempt_rows_number_failures_per_stage(tmp_path: Path) -> None:
    """T-22, BR-10: 시도 행 retry 표시는 그 시도 단계의 실패 수/상한이다."""
    _, outcome, _ = _run(tmp_path, tests=[False, False, True], gate=[False])
    rows = _attempt_rows(outcome, 3)
    assert [(r["role"], r["retry"]) for r in rows] == [
        ("test", "1/3"), ("test", "2/3"), ("test", ""),
        ("implement", "1/3"), ("implement", "2/3"), ("implement", "3/3"),
    ]  # fmt: skip
