"""생산 컨텍스트 포트: 외부 경계 Protocol (아키텍처 §3.2).

T-13: 이슈 저장소(ERD issue·issue_dependency, spec_document·spec_check 조회)와
이슈 추적기(GitHub, gh CLI) 경계 (F-05, AC-05.1~05.5).
T-10: 로컬 모델 서버 경계 (아키텍처 §2.1 L·I, §8, NFR-03).
T-14: 이슈 실행 루프 경계. 코딩 에이전트(OpenCode), 작업 폴더(git), 이슈 관문, PR,
문서 부분, 실행 기록.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from sf.production.domain import AttemptClose, PlanTask


class TrackerUnavailable(Exception):
    """이슈 추적기(GitHub)에 연결할 수 없다 (AC-05.4)."""


class ModelServerDown(Exception):
    """모델 서버가 죽었거나 응답하지 않는다(연결 거부·시간 초과·5xx).

    재시도 횟수에 넣지 않는다 (BR-10, AC-07.1).
    """


class MockUnavailable(Exception):
    """스웨거 목 서버를 띄우지 못함 (T-25). 화면 이슈는 목 서버 없이 계속 돈다."""


class ModelRequestRejected(Exception):
    """모델 서버가 요청을 거부했다(4xx: 잘못된 요청·없는 모델). 서버 중단이 아니다."""


@dataclass(frozen=True)
class IssueRecord:
    """issue 한 행."""

    id: str
    task_key: str
    github_number: int | None
    title: str
    area: str
    state: str
    branch: str | None = None


class IssueTracker(Protocol):
    """GitHub 이슈. 연결이 안 되면 TrackerUnavailable."""

    def create_issue(self, title: str, body: str, labels: list[str]) -> int: ...

    def issue_state(self, number: int) -> str: ...

    def close_issue(self, number: int) -> None: ...


class IssueRepository(Protocol):
    """공장 DB의 이슈 기록과, 이슈 생성 조건에 필요한 명세 상태 조회."""

    def package_id(self, name: str) -> str | None: ...

    def document_statuses(self, package_id: str) -> dict[str, str]: ...

    def latest_check_verdict(self, package_id: str) -> str | None: ...

    def issues(self, package_id: str) -> list[IssueRecord]: ...

    def add_issue(self, package_id: str, task: PlanTask, state: str) -> str: ...

    def add_dependency(self, issue_id: str, depends_on_id: str) -> None: ...

    def set_github_number(self, issue_id: str, number: int) -> None: ...

    def mark_done(self, issue_id: str) -> None:
        """검토 대기 이슈를 완료로 바꾼다. 사람이 브랜치를 병합한 뒤에만 (BR-12)."""
        ...

    def reopen_issue(self, issue_id: str, state: str) -> None:
        """GitHub 번호를 비우고 state 로 되돌린다 (T-33, AC-18.3)."""
        ...

    def transaction(self) -> AbstractContextManager[None]: ...

    def replan_issue(self, issue_id: str, task: PlanTask) -> None:
        """제목·영역을 계획대로 고치고 선행 작업을 비운다 (T-22)."""
        ...

    def set_synced_at(self, issue_id: str, synced_at: datetime) -> None: ...


@dataclass(frozen=True)
class ChatMessage:
    """대화 메시지 하나 (OpenAI 호환 role·content)."""

    role: str
    content: str


@dataclass(frozen=True)
class ChatReply:
    """모델의 답. reasoning 은 생각 과정(없으면 빈 문자열)."""

    content: str
    reasoning: str
    model: str


class ModelServer(Protocol):
    """로컬 모델 서버. 서버가 죽으면 ModelServerDown, 요청이 거부되면 ModelRequestRejected."""

    def chat(self, messages: Sequence[ChatMessage], max_tokens: int) -> ChatReply: ...


@dataclass(frozen=True)
class AgentRun:
    """코딩 에이전트 한 번의 결과. summary 는 화면에 남길 한 줄."""

    ok: bool
    summary: str


class CodingAgent(Protocol):
    """코딩 에이전트(OpenCode). transcript 에 응답 전체를 남긴다. 서버가 죽으면 ModelServerDown."""

    def run(self, role: str, prompt: str, transcript: Path) -> AgentRun: ...


class Workspace(Protocol):
    """대상 프로젝트의 git 작업 폴더."""

    def start_branch(self, name: str) -> None: ...

    def uncommitted_elsewhere(self, branch: str) -> tuple[str, ...]:
        """branch 가 아닌 곳에서 커밋하지 않은 파일. branch 위라면 빈 튜플 (T-22)."""
        ...

    def set_aside_all(self, label: str) -> tuple[str, ...]:
        """커밋하지 않은 파일을 모두 치우고(되살릴 수 있게) 그 경로를 돌려준다 (T-22)."""
        ...

    def set_aside_code(self, label: str) -> tuple[str, ...]:
        """테스트가 아닌 바뀐 파일을 치우고(되살릴 수 있게) 그 경로를 돌려준다 (T-22)."""
        ...

    def pending_tests(self) -> dict[str, str]:
        """아직 커밋하지 않은 테스트 파일 (경로 → 본문, T-22)."""
        ...

    def commit_all(self, message: str) -> str | None:
        """바뀐 파일을 모두 커밋하고 커밋 해시를 돌려준다. 바뀐 것이 없으면 None."""
        ...

    def head(self) -> str: ...

    def find_commit(self, message: str) -> str | None:
        """지금 브랜치에서 제목이 message 인 가장 최근 커밋 (테스트 보호 기준, T-15)."""
        ...

    def push(self, branch: str) -> None: ...

    def has_remote(self) -> bool:
        """origin 원격이 있는가. `sf new --no-github` 프로젝트는 없다 (로컬 검토)."""
        ...


@dataclass(frozen=True)
class CheckOutcome:
    """관문 검사 하나 (ERD check_result, PRD §7.2 번호)."""

    check_no: int
    name: str
    tool: str
    tool_version: str
    verdict: str
    metric: str | None
    output_path: str
    warnings: tuple[str, ...] = ()  # 통과시켰지만 검토자가 볼 것


@dataclass(frozen=True)
class GateOutcome:
    """이슈 관문 한 번. passed 는 실패 검사가 없을 때 참이다."""

    passed: bool
    checks: tuple[CheckOutcome, ...]

    @property
    def failed(self) -> tuple[CheckOutcome, ...]:
        return tuple(c for c in self.checks if c.verdict == "fail")

    @property
    def changed_tests(self) -> tuple[str, ...]:
        """사람 예외로 통과한 테스트 변경 목록 (검사 13 경고, BR-21)."""
        return tuple(line for c in self.checks if c.check_no == 13 for line in c.warnings)


@dataclass(frozen=True)
class GateRequest:
    """관문 한 번의 입력. base 는 테스트 보호의 기준 커밋(테스트 작성 커밋), related 는 관련 ID."""

    base: str | None
    related: tuple[str, ...]
    # 사람 작성 시도(--human)면 테스트 수정은 경고로 남긴다 (BR-21 사람 예외, T-21)
    human: bool = False


class IssueGate(Protocol):
    """이슈 관문 (PRD §7.2 검사 1~15, T-15). 원본 출력은 out_dir 에 남긴다."""

    def check(self, out_dir: Path, request: GateRequest) -> GateOutcome: ...


class PullRequests(Protocol):
    """PR 을 열기만 한다. 병합하지 않는다 (BR-12). 연결이 안 되면 TrackerUnavailable."""

    def open_pr(self, branch: str, title: str, body: str) -> int: ...


class MockServer(Protocol):
    """docs/7-swagger.json 목 서버 (T-25, F-13, AC-13.1). localhost 에서만 연다."""

    def start(self, log: Path) -> str:
        """띄우고 기본 주소(http://127.0.0.1:<포트>)를 돌려준다. 못 띄우면 MockUnavailable."""
        ...

    def stop(self) -> None: ...


class ContextSource(Protocol):
    """관련 ID 의 문서 부분만 꺼낸다 (AC-06.2)."""

    def excerpt(self, keys: Sequence[str]) -> str: ...

    def screen(self, keys: Sequence[str]) -> str:
        """화면 이슈에 넘길 것: 와이어프레임 해당 부분과 통합 가이드만 (T-22)."""
        ...


@dataclass(frozen=True)
class ModelProfile:
    """생성 모델 설정 (ERD model_profile). sampling 은 JSON 문자열."""

    name: str
    model_hash: str
    quantization: str
    context_length: int
    sampling: str
    license: str
    model_card_path: str


@dataclass(frozen=True)
class RunIssue:
    """실행 루프가 읽는 issue 한 행."""

    id: str
    task_key: str
    github_number: int | None
    title: str
    area: str
    state: str
    retry_count: int = 0


@dataclass(frozen=True)
class AttemptRow:
    """attempt 한 행 (이어서 하기·재시도 횟수 판정용)."""

    seq: int
    role: str
    author: str
    close: AttemptClose | None
    prompt_path: str | None = None


@dataclass(frozen=True)
class NewAttempt:
    """새 attempt 한 행."""

    issue_id: str
    seq: int
    role: str
    author: str
    model_profile_id: str | None
    prompt_version: str | None
    prompt_path: str | None
    response_path: str | None
    started_at: str


class RunRepository(Protocol):
    """실행 기록 (ERD run·attempt·gate_result·check_result·model_profile, issue 상태)."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def package_id(self, name: str) -> str | None: ...

    def run_issues(self, package_id: str) -> list[RunIssue]: ...

    def dependencies(self, package_id: str) -> dict[str, set[str]]: ...

    def backend_approved(self) -> bool: ...

    def start_run(self, run_key: str, device: str, started_at: str) -> str: ...

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None: ...

    def profile_id(self, profile: ModelProfile, created_at: str) -> str: ...

    def attempts(self, issue_id: str) -> list[AttemptRow]: ...

    def add_attempt(self, record: NewAttempt) -> str: ...

    def close_attempt(self, attempt_id: str, close: AttemptClose, ended_at: str) -> None: ...

    def add_gate(
        self, run_id: str, attempt_id: str, commit_sha: str, gate: GateOutcome, created_at: str
    ) -> None: ...

    def set_issue(
        self, issue_id: str, state: str, retry_count: int, branch: str | None
    ) -> None: ...

    def set_pr(self, issue_id: str, pr_number: int) -> None: ...


# ---------------------------------------------------------------- T-20 자체 평가 세트


@dataclass(frozen=True)
class TestTally:
    """테스트 실행 결과: 통과 수, 전체 수, 원본 출력."""

    passed: int
    total: int
    output: str

    @property
    def ok(self) -> bool:
        return self.total > 0 and self.passed == self.total


class BenchSuite(Protocol):
    """기준 명세 세트 (bench/suites/<세트>). 정답 테스트는 채점 때만 넣는다 (AC-12.2)."""

    def packages(self) -> list[str]: ...

    def prepare(self, package: str, workspace: Path) -> str:
        """시작 코드·명세만 작업 폴더에 놓고 작업 설명을 돌려준다. 정답은 넣지 않는다."""
        ...

    def visible(self, workspace: Path) -> TestTally:
        """작업 폴더에 보이는 테스트를 돈다 (재시도 판단용)."""
        ...

    def grade(self, package: str, workspace: Path, out_dir: Path) -> TestTally:
        """작업 폴더 복사본에 정답 테스트를 넣어 채점한다."""
        ...


class MemoryProbe(Protocol):
    """실행 중 최대 메모리(GB) 측정. 잴 수 없으면 None."""

    def start(self) -> None: ...

    def stop(self) -> float | None: ...


class BenchRepository(Protocol):
    """평가 실행 기록 (ERD run, kind=bench)."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def start_bench_run(self, run_key: str, device: str, started_at: str) -> str: ...

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None: ...


@dataclass(frozen=True)
class DetailIssue:
    """이슈 상세용 issue 한 행 (T-32, WF-F06)."""

    id: str
    task_key: str
    github_number: int | None
    title: str
    area: str
    state: str
    branch: str | None


@dataclass(frozen=True)
class FailedCheck:
    """시도의 관문에서 실패한 검사 하나 (ERD check_result, PRD §7.2 번호)."""

    check_no: int
    name: str
    metric: str | None


@dataclass(frozen=True)
class AttemptTime:
    """시도 하나에 든 시간의 원자료 (T-22). 사람 시도는 기록 형식이 없으면 시간을 모른다."""

    issue_id: str
    author: str
    record_version: str | None
    started_at: str
    ended_at: str | None


@dataclass(frozen=True)
class AttemptTrace:
    """시도 하나의 결과와 기록 위치, 실패 검사 (T-32, AC-14.2)."""

    seq: int
    role: str
    author: str
    outcome: str | None
    prompt_path: str | None
    failed: tuple[FailedCheck, ...]


class IssueDetailRepository(Protocol):
    """이슈 상세 조회 (T-32, ERD issue·issue_dependency·attempt·gate_result·check_result)."""

    def package_id(self, name: str) -> str | None: ...

    def detail_issues(self, package_id: str) -> list[DetailIssue]: ...

    def attempt_traces(self, issue_id: str) -> list[AttemptTrace]:
        """시도 순서대로. 실패 검사는 그 시도의 이슈 관문 결과에서."""
        ...

    def attempt_times(self, package_id: str) -> list[AttemptTime]: ...

    def dependents(self, issue_id: str) -> list[DetailIssue]:
        """이 이슈에 의존하는 이슈들."""
        ...
