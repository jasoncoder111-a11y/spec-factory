"""T-14 이슈 실행 루프 (sf run) 도메인·유스케이스·명령 테스트.

가짜 에이전트·작업 폴더·관문과 실제 SQLite 를 쓴다.

관련: T-14, F-06, AC-06.1~06.6, SC-03, BR-09, BR-10, BR-12, BR-23, WF-F04, 7-cli-spec §4.
관문 검사 1~15와 테스트 보호(BR-21)는 T-15 에서 채운다. 여기서는 관문을 포트로 바꿔 끼운다.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.store import SqliteRunRepository, open_store
from sf.production.domain import (
    BackendNotApproved,
    PlanTask,
    branch_name,
    ensure_can_start,
    parse_plan_tasks,
    ready_issue_ids,
)
from sf.production.ports import (
    AgentRun,
    ChatMessage,
    ChatReply,
    CheckOutcome,
    GateOutcome,
    GateRequest,
    ModelProfile,
    ModelServerDown,
    TrackerUnavailable,
)
from sf.production.services import RunPorts, RunRequest, run_issue

PKG = "edu-record"
NOW = datetime(2027, 1, 12, 9, 0, tzinfo=UTC)
PLAN = """\
# 지어낸 실행계획

- [ ] T-01 교육 과정 모델
  관련: FR-01, ENT-01 · 의존: 없음 · 영역: db · 복잡도: 중
  - [ ] 마이그레이션이 통과한다
- [ ] T-02 수강 기록 API
  관련: FR-02, API-01 · 의존: T-01 · 영역: be · 복잡도: 상
  - [ ] 목록 API가 응답한다
- [ ] T-03 수강 기록 화면
  관련: WF-01 · 의존: 없음 · 영역: fe · 복잡도: 중
  - [ ] 화면이 열린다
"""
PROFILE = ModelProfile(
    name="qwen3.6-35b-a3b",
    model_hash="sha256:abc",
    quantization="UD-IQ3_S",
    context_length=32768,
    sampling='{"temperature": 0.6}',
    license="Apache-2.0",
    model_card_path="docs/env.md",
)
_OPEN: list[sqlite3.Connection] = []


@pytest.fixture(autouse=True)
def _close_connections() -> Iterator[None]:
    yield
    while _OPEN:
        _OPEN.pop().close()


# ---------------------------------------------------------------- 가짜 포트


@dataclass
class FakeAgent:
    """역할별 실행을 기록한다. fail_roles 의 역할은 실패, down 이면 서버 중단."""

    calls: list[tuple[str, str]] = field(default_factory=list)
    fail_roles: tuple[str, ...] = ()
    down: bool = False

    def run(self, role: str, prompt: str, transcript: Path) -> AgentRun:
        if self.down:
            raise ModelServerDown("연결 거부")
        self.calls.append((role, prompt))
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text(f"{role} 응답", encoding="utf-8")
        return AgentRun(ok=role not in self.fail_roles, summary=f"{role} 끝")


@dataclass
class FakeWorkspace:
    events: list[str] = field(default_factory=list)
    commits: int = 0
    remote: bool = True
    drafts: list[dict[str, str]] = field(default_factory=list)  # 시도마다 쓴 테스트 파일
    strays: list[tuple[str, ...]] = field(default_factory=list)  # 시도마다 잘못 쓴 구현 파일
    elsewhere: tuple[str, ...] = ()  # 다른 브랜치에서 커밋하지 않은 파일
    leftovers: tuple[str, ...] = ()  # 사람 필요로 끝날 때 남은 파일

    def start_branch(self, name: str) -> None:
        self.events.append(f"branch {name}")

    def uncommitted_elsewhere(self, branch: str) -> tuple[str, ...]:
        return self.elsewhere

    def set_aside_code(self, label: str) -> tuple[str, ...]:
        return self.strays.pop(0) if self.strays else ()

    def set_aside_all(self, label: str) -> tuple[str, ...]:
        self.events.append(f"aside {label}")
        return self.leftovers

    def pending_tests(self) -> dict[str, str]:
        return self.drafts.pop(0) if self.drafts else {"backend/apps/x/tests/test_x.py": ""}

    def commit_all(self, message: str) -> str | None:
        self.commits += 1
        self.events.append(f"commit {message}")
        return f"sha{self.commits}"

    def head(self) -> str:
        return f"sha{self.commits}"

    def find_commit(self, message: str) -> str | None:
        return "sha-found" if self.commits else None

    def has_remote(self) -> bool:
        return self.remote

    def push(self, branch: str) -> None:
        self.events.append(f"push {branch}")


@dataclass
class FakeGate:
    """verdicts 를 차례로 낸다 (True 통과). 실패면 검사 2 커버리지 실패."""

    verdicts: list[bool]
    calls: int = 0
    requests: list[GateRequest] = field(default_factory=list)
    changed_tests: tuple[str, ...] = ()

    def check(self, out_dir: Path, request: GateRequest) -> GateOutcome:
        self.requests.append(request)
        passed = self.verdicts[min(self.calls, len(self.verdicts) - 1)]
        self.calls += 1
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "check-02.txt"
        out.write_text("coverage 76%\nFAILED test_due_soon_boundary", encoding="utf-8")
        checks = (
            CheckOutcome(1, "테스트", "pytest", "9.0.0", "pass", "12 passed", str(out_dir / "1")),
            CheckOutcome(
                2, "커버리지", "coverage", "7.13", "pass" if passed else "fail", "76%", str(out)
            ),
            CheckOutcome(
                13, "테스트 보호", "sf", "t15", "warn", None, str(out), self.changed_tests
            ),
        )
        return GateOutcome(passed, checks)


@dataclass
class FakePulls:
    opened: list[tuple[str, str, str]] = field(default_factory=list)
    down: bool = False

    def open_pr(self, branch: str, title: str, body: str) -> int:
        if self.down:
            raise TrackerUnavailable("gh 인증 없음")
        self.opened.append((branch, title, body))
        return 31


@dataclass
class FakeContext:
    asked: list[tuple[str, ...]] = field(default_factory=list)

    def excerpt(self, keys: Sequence[str]) -> str:
        self.asked.append(tuple(keys))
        return "\n".join(f"### {k}\n{k} 본문" for k in keys)

    def screen(self, keys: Sequence[str]) -> str:
        return "와이어프레임 절과 통합 가이드"


@dataclass
class FakeModel:
    down: bool = False

    def chat(self, messages: Sequence[ChatMessage], max_tokens: int) -> ChatReply:
        if self.down:
            raise ModelServerDown("연결 거부")
        return ChatReply("1. 모델 2. 테스트", "", PROFILE.name)


# ---------------------------------------------------------------- 준비


def _db(path: Path) -> sqlite3.Connection:
    conn = open_store(path)
    _OPEN.append(conn)
    return conn


def _seed(conn: sqlite3.Connection, backend_approved: bool = False) -> None:
    """패키지와 이슈 3건 (#11 db, #12 be ← #11, #13 fe)."""
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES ('pkg', ?, ?, '/x')",
        (NOW.isoformat(), PKG),
    )
    for n, task in enumerate(parse_plan_tasks(PLAN), start=1):
        conn.execute(
            "INSERT INTO issue (id, created_at, package_id, task_key, github_number, title, area,"
            " state) VALUES (?, ?, 'pkg', ?, ?, ?, ?, 'waiting')",
            (f"i{n}", NOW.isoformat(), task.key, 10 + n, task.title, task.area),
        )
    conn.execute("INSERT INTO issue_dependency VALUES ('i2', 'i1')")
    if backend_approved:
        conn.execute(
            "INSERT INTO approval (id, created_at, stage, target_kind, target_ref, target_hash,"
            " approver, decision, decided_at) VALUES ('a', ?, 'backend', 'commit', 'c', 'c',"
            " '이품질', 'approved', ?)",
            (NOW.isoformat(), NOW.isoformat()),
        )


class FakeHistory:
    """승인한 커밋 뒤로 main 에서 바뀐 파일이 없는 저장소 (T-22)."""

    def changed_since(self, commit: str) -> tuple[str, ...]:
        return ()


@dataclass
class World:
    conn: sqlite3.Connection
    agent: FakeAgent
    workspace: FakeWorkspace
    gate: FakeGate
    pulls: FakePulls
    context: FakeContext
    model: FakeModel
    mock: Any = None
    test_filter: Any = lambda files: ()
    history: Any = field(default_factory=FakeHistory)

    def ports(self) -> RunPorts:
        return RunPorts(
            SqliteRunRepository(self.conn),
            self.agent,
            self.workspace,
            self.gate,
            self.pulls,
            self.context,
            self.model,
            self.mock,
            self.test_filter,
        )

    def rows(self, sql: str) -> list[tuple[object, ...]]:
        return [tuple(r) for r in self.conn.execute(sql).fetchall()]


def _world(tmp_path: Path, gate: list[bool], **changes: object) -> World:
    conn = _db(tmp_path / "factory.db")
    _seed(conn, bool(changes.pop("backend_approved", False)))
    values: dict[str, object] = {
        "agent": FakeAgent(),
        "workspace": FakeWorkspace(),
        "gate": FakeGate(gate),
        "pulls": FakePulls(),
        "context": FakeContext(),
        "model": FakeModel(),
    }
    values.update(changes)
    return World(conn, **values)  # type: ignore[arg-type]


def _request(tmp_path: Path, number: int | str | None = None, **changes: object) -> RunRequest:
    values: dict[str, object] = {
        "package": PKG,
        "run_key": "RUN-20270112-1",
        "device": "macbook",
        "run_dir": tmp_path / ".sf" / "runs" / "RUN-20270112-1",
        "number": number,
        "human": False,
        "max_retry": 3,
        "tasks": {t.key: t for t in parse_plan_tasks(PLAN)},
        "profile": PROFILE,
    }
    values.update(changes)
    return RunRequest(**values)  # type: ignore[arg-type]


def _clock() -> datetime:
    return NOW


# ---------------------------------------------------------------- 도메인


def test_branch_name_uses_issue_number() -> None:
    """F-06: 이슈마다 feature-<번호> 브랜치."""
    assert branch_name(12) == "feature-12"


def test_fe_issue_needs_valid_backend_approval() -> None:
    """AC-06.1, BR-09: backend 승인이 유효하기 전에는 화면 이슈를 시작하지 않는다."""
    with pytest.raises(BackendNotApproved):
        ensure_can_start("fe", backend_approved=False)
    ensure_can_start("fe", backend_approved=True)
    ensure_can_start("be", backend_approved=False)


@dataclass(frozen=True)
class _Issue:
    id: str
    area: str
    state: str


def test_ready_issues_follow_dependencies_and_backend_approval() -> None:
    """BR-08·BR-09: 선행 이슈가 모두 완료여야 하고, fe 는 backend 승인도 있어야 한다."""
    issues = [_Issue("a", "db", "done"), _Issue("b", "be", "waiting"), _Issue("c", "be", "waiting"),
              _Issue("d", "fe", "ready"), _Issue("e", "be", "needs_human")]  # fmt: skip
    deps = {"b": {"a"}, "c": {"e"}}
    assert ready_issue_ids(issues, deps, backend_approved=False) == ["b"]
    assert ready_issue_ids(issues, deps, backend_approved=True) == ["b", "d"]


# ---------------------------------------------------------------- 유스케이스


def test_run_passes_and_records_stages_in_order(tmp_path: Path) -> None:
    """F-06: 브랜치 → 문서 부분 → 계획 → 테스트 → 구현 → 관문 → PR 순서가 역할별 시도에 남는다."""
    world = _world(tmp_path, gate=[True])
    outcome = run_issue(world.ports(), _request(tmp_path), _clock)
    assert outcome.verdict == "pass"
    assert outcome.issue is not None and outcome.issue.github_number == 11
    assert outcome.pr_number == 31
    stages = [
        json.loads(line)
        for line in (tmp_path / ".sf/runs/RUN-20270112-1/11/stages.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [(s["stage"], s["seq"], s["role"]) for s in stages] == [
        ("branch", 1, "test"),
        ("extract", 1, "test"),
        ("plan", 1, "test"),
        ("test", 1, "test"),
        ("implement", 2, "implement"),
        ("gate", 2, "implement"),
        ("pr", 2, "implement"),
    ]
    assert world.rows("SELECT seq, role, author, outcome, counted FROM attempt ORDER BY seq") == [
        (1, "test", "agent", "pass", 1),
        (2, "implement", "agent", "pass", 1),
    ]
    assert world.rows("SELECT state, branch, pr_number, retry_count FROM issue WHERE id='i1'") == [
        ("review", "feature-11", 31, 0)
    ]
    assert world.rows("SELECT kind, run_key, device, verdict FROM run") == [
        ("run", "RUN-20270112-1", "macbook", "pass")
    ]
    assert world.workspace.events[0] == "branch feature-11"
    assert world.workspace.events[-1] == "push feature-11"


def test_gate_gets_test_commit_as_protection_base(tmp_path: Path) -> None:
    """T-15, BR-21: 관문의 테스트 보호 기준은 테스트 작성 커밋, 관련 ID 는 작업 번호와 관련 줄."""
    world = _world(tmp_path, gate=[False, True])
    run_issue(world.ports(), _request(tmp_path), _clock)
    assert [r.base for r in world.gate.requests] == ["sha1", "sha1"]
    assert world.gate.requests[0].related == ("T-01", "FR-01", "ENT-01")


def test_resumed_gate_finds_test_commit(tmp_path: Path) -> None:
    world = _world(tmp_path, gate=[True], agent=DownOnImplement())
    run_issue(world.ports(), _request(tmp_path), _clock)
    world.agent = FakeAgent()
    run_issue(world.ports(), _request(tmp_path, run_key="RUN-20270112-2"), _clock)
    assert world.gate.requests[-1].base == "sha-found"


def test_test_writing_and_implementation_are_separate_agent_runs(tmp_path: Path) -> None:
    """AC-06.3: 테스트 작성과 구현은 별도 에이전트 실행이다. 문서는 관련 ID 부분만 (AC-06.2)."""
    world = _world(tmp_path, gate=[True])
    run_issue(world.ports(), _request(tmp_path), _clock)
    assert [role for role, _ in world.agent.calls] == ["test", "implement"]
    assert world.context.asked == [("T-01", "FR-01", "ENT-01")]
    test_prompt, implement_prompt = (p for _, p in world.agent.calls)
    assert "FR-01 본문" in test_prompt and "마이그레이션이 통과한다" in test_prompt
    assert "테스트를 고치지" in implement_prompt


def test_pr_is_opened_not_merged_and_closes_issue(tmp_path: Path) -> None:
    """AC-06.4, BR-12: 공장은 PR 을 열기만 한다. 본문에 이슈 번호."""
    world = _world(tmp_path, gate=[True])
    run_issue(world.ports(), _request(tmp_path), _clock)
    ((branch, title, body),) = world.pulls.opened
    assert (branch, title) == ("feature-11", "#11 [DB] T-01 교육 과정 모델")
    assert "Closes #11" in body


def test_gate_failure_retries_with_failure_output(tmp_path: Path) -> None:
    """SC-03.1, F-07: 관문 실패면 실패 출력을 붙여 구현을 다시 시킨다."""
    world = _world(tmp_path, gate=[False, True])
    outcome = run_issue(world.ports(), _request(tmp_path), _clock)
    assert outcome.verdict == "pass"
    assert [role for role, _ in world.agent.calls] == ["test", "implement", "implement"]
    retry_prompt = world.agent.calls[-1][1]
    assert "FAILED test_due_soon_boundary" in retry_prompt
    assert world.rows("SELECT seq, outcome FROM attempt ORDER BY seq") == [
        (1, "pass"), (2, "fail"), (3, "pass")
    ]  # fmt: skip
    assert world.rows("SELECT retry_count FROM issue WHERE id='i1'") == [(1,)]
    assert world.rows("SELECT verdict FROM gate_result ORDER BY created_at, rowid") == [
        ("fail",), ("pass",)
    ]  # fmt: skip
    checks = world.rows("SELECT check_no, tool, tool_version FROM check_result ORDER BY rowid")
    assert checks[:2] == [
        (1, "pytest", "9.0.0"), (2, "coverage", "7.13")
    ]  # fmt: skip


def test_retry_limit_makes_issue_need_human(tmp_path: Path) -> None:
    """SC-03.3, BR-10: 세 번 실패하면 사람 필요. PR 은 없다."""
    world = _world(tmp_path, gate=[False])
    outcome = run_issue(world.ports(), _request(tmp_path), _clock)
    assert outcome.verdict == "needs_human"
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("needs_human", 3)]
    assert world.pulls.opened == []
    assert outcome.attempts[-1].failed_checks[0].output_path.endswith("check-02.txt")
    assert world.rows("SELECT verdict FROM run") == [("needs_human",)]


def test_max_retry_option_lowers_limit(tmp_path: Path) -> None:
    """7-cli-spec: --max-retry <n>."""
    world = _world(tmp_path, gate=[False])
    run_issue(world.ports(), _request(tmp_path, max_retry=1), _clock)
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("needs_human", 1)]


def test_server_down_aborts_without_counting_and_resumes(tmp_path: Path) -> None:
    """AC-07.1, BR-10: 서버 중단 시도는 세지 않고, 다시 돌리면 그 단계부터 이어서 한다."""
    world = _world(tmp_path, gate=[True])
    run_issue(world.ports(), _request(tmp_path), _clock)
    # 구현 단계에서 서버가 죽은 상황을 새 이슈로 만든다
    world.conn.execute("UPDATE issue SET state='done' WHERE id='i1'")
    world.agent.down = True
    down = run_issue(world.ports(), _request(tmp_path, run_key="RUN-20270112-2"), _clock)
    assert down.verdict == "aborted"
    assert world.rows("SELECT seq, outcome, counted FROM attempt WHERE issue_id='i2'") == [
        (1, "aborted", 0)
    ]
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i2'") == [("in_progress", 0)]
    world.agent.down = False
    again = run_issue(world.ports(), _request(tmp_path, run_key="RUN-20270112-3"), _clock)
    assert again.verdict == "pass"
    rows = world.rows("SELECT seq, role, outcome FROM attempt WHERE issue_id='i2' ORDER BY seq")
    assert rows == [
        (1, "test", "aborted"), (2, "test", "pass"), (3, "implement", "pass")
    ]  # fmt: skip


class DownOnImplement(FakeAgent):
    """테스트는 쓰고 구현에서 서버가 죽는 에이전트."""

    def run(self, role: str, prompt: str, transcript: Path) -> AgentRun:
        if role == "implement":
            raise ModelServerDown("연결 거부")
        return super().run(role, prompt, transcript)


def test_resume_skips_passed_test_attempt(tmp_path: Path) -> None:
    """이어서 하기: 테스트 시도가 통과했으면 다음 실행은 구현부터 한다."""
    world = _world(tmp_path, gate=[True], agent=DownOnImplement())
    assert run_issue(world.ports(), _request(tmp_path), _clock).verdict == "aborted"
    world.agent = FakeAgent()
    outcome = run_issue(world.ports(), _request(tmp_path, run_key="RUN-20270112-2"), _clock)
    assert outcome.verdict == "pass"
    assert [role for role, _ in world.agent.calls] == ["implement"]
    assert world.workspace.events.count("branch feature-11") == 2


def test_plan_model_down_aborts_test_attempt(tmp_path: Path) -> None:
    world = _world(tmp_path, gate=[True], model=FakeModel(down=True))
    assert run_issue(world.ports(), _request(tmp_path), _clock).verdict == "aborted"
    assert world.rows("SELECT role, outcome, counted FROM attempt") == [("test", "aborted", 0)]


def test_failed_test_agent_counts_as_failure(tmp_path: Path) -> None:
    """테스트 작성 에이전트가 실패하면 센다. 상한 안에서 테스트부터 다시 한다."""
    world = _world(tmp_path, gate=[True], agent=FakeAgent(fail_roles=("test",)))
    outcome = run_issue(world.ports(), _request(tmp_path, max_retry=2), _clock)
    assert outcome.verdict == "needs_human"
    assert world.rows("SELECT role, outcome FROM attempt ORDER BY seq") == [
        ("test", "fail"), ("test", "fail")
    ]  # fmt: skip


def test_fe_issue_is_refused_before_backend_approval(tmp_path: Path) -> None:
    """AC-06.1: 번호로 fe 이슈를 골라도 backend 승인이 없으면 시작하지 않는다."""
    world = _world(tmp_path, gate=[True])
    with pytest.raises(BackendNotApproved):
        run_issue(world.ports(), _request(tmp_path, number=13), _clock)
    assert world.rows("SELECT COUNT(*) FROM attempt") == [(0,)]
    assert world.rows("SELECT state FROM issue WHERE id='i3'") == [("waiting",)]


def test_fe_issue_runs_after_backend_approval(tmp_path: Path) -> None:
    world = _world(tmp_path, gate=[True], backend_approved=True)
    assert run_issue(world.ports(), _request(tmp_path, number=13), _clock).verdict == "pass"


def test_without_number_picks_first_ready_and_skips_blocked(tmp_path: Path) -> None:
    """번호가 없으면 준비된 다음 이슈. #12 는 #11 대기, #13 은 backend 승인 전."""
    world = _world(tmp_path, gate=[True])
    outcome = run_issue(world.ports(), _request(tmp_path), _clock)
    assert outcome.issue is not None and outcome.issue.task_key == "T-01"
    idle = run_issue(world.ports(), _request(tmp_path, run_key="RUN-20270112-2"), _clock)
    assert idle.verdict == "idle"
    assert idle.blocked_fe == 1


def test_human_commit_is_gated_and_recorded_as_human(tmp_path: Path) -> None:
    """AC-06.6, BR-23: --human 은 사람이 고친 커밋을 관문에 올리고 author=human 으로 남긴다."""
    world = _world(tmp_path, gate=[True])
    world.conn.execute("UPDATE issue SET state='needs_human', retry_count=3 WHERE id='i1'")
    outcome = run_issue(world.ports(), _request(tmp_path, number=11, human=True), _clock)
    assert outcome.verdict == "pass"
    assert world.agent.calls == []
    assert world.rows("SELECT role, author, model_profile_id, outcome FROM attempt") == [
        ("implement", "human", None, "pass")
    ]
    assert world.rows("SELECT state, retry_count FROM issue WHERE id='i1'") == [("review", 0)]
    assert world.rows("SELECT commit_sha FROM gate_result") == [("sha0",)]
    assert [r.human for r in world.gate.requests] == [True]  # 테스트 수정은 경고 (T-21)


def test_changed_tests_are_listed_in_the_pr(tmp_path: Path) -> None:
    """SC-03.E1a, BR-21: 사람 예외로 통과한 테스트 변경은 검토자가 PR 에서 본다."""
    world = _world(tmp_path, gate=[True])
    world.gate.changed_tests = ("tests/test_ops.py:3 단언 약화",)
    world.conn.execute("UPDATE issue SET state='needs_human' WHERE id='i1'")
    run_issue(world.ports(), _request(tmp_path, number=11, human=True), _clock)
    ((_, _, body),) = world.pulls.opened
    assert "바뀐 테스트 (검토 필요)" in body
    assert "- tests/test_ops.py:3 단언 약화" in body


def test_cli_run_shows_changed_tests(project: World, capsys: pytest.CaptureFixture[str]) -> None:
    """SC-03.E1a: 원격이 없으면 PR 이 없으므로 화면에서도 목록을 보인다."""
    project.gate.changed_tests = ("tests/test_ops.py:3 단언 약화",)
    assert cli.main(["run", "11", "--human", "--minutes", "5"]) == 0
    out = capsys.readouterr().out
    assert "바뀐 테스트 1건" in out and "tests/test_ops.py:3 단언 약화" in out


def test_human_commit_failing_gate_goes_back_to_needs_human(tmp_path: Path) -> None:
    world = _world(tmp_path, gate=[False])
    outcome = run_issue(world.ports(), _request(tmp_path, number=11, human=True), _clock)
    assert outcome.verdict == "fail"
    assert world.rows("SELECT state FROM issue WHERE id='i1'") == [("needs_human",)]


def test_agent_attempt_records_model_profile_once(tmp_path: Path) -> None:
    """ERD attempt: 에이전트 시도는 model_profile 이 있어야 한다. 같은 프로필은 한 행."""
    world = _world(tmp_path, gate=[False, True])
    run_issue(world.ports(), _request(tmp_path), _clock)
    assert world.rows("SELECT name, quantization, context_length FROM model_profile") == [
        ("qwen3.6-35b-a3b", "UD-IQ3_S", 32768)
    ]
    assert world.rows("SELECT COUNT(DISTINCT model_profile_id) FROM attempt") == [(1,)]
    paths = world.rows("SELECT prompt_path, response_path FROM attempt ORDER BY seq")
    assert all(Path(str(p)).is_file() and Path(str(r)).is_file() for p, r in paths)


def test_pr_failure_keeps_issue_in_progress(tmp_path: Path) -> None:
    world = _world(tmp_path, gate=[True], pulls=FakePulls(down=True))
    outcome = run_issue(world.ports(), _request(tmp_path), _clock)
    assert outcome.verdict == "fail"
    assert outcome.pr_error == "gh 인증 없음"
    assert world.rows("SELECT state FROM issue WHERE id='i1'") == [("in_progress",)]


def test_done_issue_is_not_runnable(tmp_path: Path) -> None:
    from sf.production.domain import IssueNotRunnable

    world = _world(tmp_path, gate=[True])
    world.conn.execute("UPDATE issue SET state='review' WHERE id='i1'")
    with pytest.raises(IssueNotRunnable):
        run_issue(world.ports(), _request(tmp_path, number=11), _clock)
    with pytest.raises(IssueNotRunnable):
        run_issue(world.ports(), _request(tmp_path, number=99), _clock)


# ---------------------------------------------------------------- 명령


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    root = tmp_path / "work" / PKG
    (root / "docs").mkdir(parents=True)
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    (root / "docs" / "8-plan.md").write_text(PLAN, encoding="utf-8")
    monkeypatch.chdir(root)
    world = _world(tmp_path / "state", gate=[True])
    world.conn.commit()
    monkeypatch.setattr(cli, "make_run_adapters", lambda project, config: world)
    return world


def test_cli_run_prints_progress_and_pr(project: World, capsys: pytest.CaptureFixture[str]) -> None:
    """WF-F04: 이슈 줄에 단계 표시와 [통과] PR, 로그 위치, 다음."""
    assert cli.main(["run"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("sf run · edu-record · RUN-")
    assert "모델 qwen3.5-9b (Q4_K_M)" in out.splitlines()[0]
    assert "#11 [DB] 교육 과정 모델" in out
    assert "계획 ✓ 테스트 ✓ 구현 ✓ 관문 ✓  [통과] PR #31" in out
    assert "로그: .sf/runs/RUN-" in out
    assert out.splitlines()[-1] == "다음: PR #31 을 검토·병합한 뒤 sf sync"


def test_cli_run_needs_human_exit_two(project: World, capsys: pytest.CaptureFixture[str]) -> None:
    """7-cli-spec: 상한 초과는 종료 2, 실패 출력 위치, sf status 안내."""
    project.gate.verdicts = [False]
    assert cli.main(["run", "11"]) == 2
    out = capsys.readouterr().out
    assert "재시도 1/3" in out
    assert "실패: 2 커버리지 76% — " in out
    assert "[대기] #11 상태를 '사람 필요'로 바꿈" in out
    assert out.splitlines()[-1] == "다음: sf status 11"


def test_cli_run_fe_without_backend_exit_three(
    project: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["run", "13"]) == 3
    out = capsys.readouterr().out
    assert "backend 승인" in out
    assert out.splitlines()[-1] == "다음: sf gate backend 후 sf approve backend"


def test_cli_run_idle_when_nothing_ready(
    project: World, capsys: pytest.CaptureFixture[str]
) -> None:
    project.conn.execute("UPDATE issue SET state='review' WHERE id='i1'")
    project.conn.commit()
    assert cli.main(["run"]) == 0
    out = capsys.readouterr().out
    assert "[대기] 준비된 이슈가 없습니다 (fe 1건은 backend 승인 전)" in out
    assert out.splitlines()[-1] == "다음: sf status"


def test_cli_run_server_down_exit_one(project: World, capsys: pytest.CaptureFixture[str]) -> None:
    project.agent.down = True
    assert cli.main(["run", "--json"]) == 1
    body = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert body["data"]["verdict"] == "aborted"
    assert body["next"] == "모델 서버를 띄운 뒤 다시 sf run 11 (docs/env.md §7)"


def test_cli_run_human_option(project: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["run", "11", "--human", "--minutes", "5"]) == 0
    assert "사람 작성" in capsys.readouterr().out
    assert project.rows("SELECT author FROM attempt") == [("human",)]


def test_cli_run_unknown_issue_exit_three(
    project: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["run", "99"]) == 3
    assert "#99" in capsys.readouterr().out


def test_run_config_reads_models_section(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """sf.toml [models] author·author_url·author_profile 을 읽는다. 없으면 docs/env.md 기본값."""
    from sf.cli.project import Project
    from sf.cli.run import run_config

    monkeypatch.delenv("SF_AUTHOR_URL", raising=False)
    (tmp_path / "sf.toml").write_text(
        '[project]\nname = "x"\n[models]\nauthor = "devstral-small-2"\n'
        'author_url = "http://127.0.0.1:9000"\n'
        '[models.author_profile]\nquantization = "Q4_K_M"\ncontext_length = 16384\n',
        encoding="utf-8",
    )
    config = run_config(Project(tmp_path, "x"))
    assert (config.profile.name, config.url) == ("devstral-small-2", "http://127.0.0.1:9000")
    assert (config.profile.quantization, config.profile.context_length) == ("Q4_K_M", 16384)
    (tmp_path / "sf.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    default = run_config(Project(tmp_path, "x"))
    assert (default.profile.name, default.profile.quantization) == ("qwen3.5-9b", "Q4_K_M")
    assert default.url == "http://127.0.0.1:8081"


def test_plan_task_is_still_importable() -> None:
    assert PlanTask.__name__ == "PlanTask"
