"""E2E 관문 규칙 (T-23, F-07, F-09, PRD §7.2 검사 15 실행·16, AC-04.1, BR-11, 7-cli-spec §4).

시나리오 문서에서 SC 를 읽고, E2E 테스트 파일과 대응하고, pytest 결과·차단 기록으로 판정하는
순수 함수만 둔다. 실행(서버·브라우저·네트워크 차단)은 어댑터가 맡는다.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from sf.gate.backend import GateCheck

CHECK_NET, CHECK_E2E = 15, 16
E2E_CHECKS = (CHECK_NET, CHECK_E2E)
NET_CHECK_NAME = "외부 연결 금지(실행)"
E2E_CHECK_NAME = "E2E"
NET_TOOL, NET_TOOL_VERSION = "sf", "t23"  # 공장 소켓 가드와 브라우저 요청 차단 기록
EXIT_PASS, EXIT_FAIL = 0, 1

_SC_RE = re.compile(r"SC-(\d+)(?!\d|\.\d)")  # 하위 번호 SC-NN.M 은 시나리오 단계다
_SC_MENTION_RE = re.compile(r"SC-(\d+)(?!\d)")
_FILE_SC_RE = re.compile(r"test_sc(\d+)(?!\d)")

ScenarioVerdict = Literal["pass", "fail", "missing"]


@dataclass(frozen=True)
class E2ERun:
    """pytest 한 번의 결과. 경로는 모두 프로젝트 기준이고 실제로 있다."""

    exit_code: int
    output_path: str
    tool_version: str
    tests_passed: int
    tests_failed: int
    failed_files: tuple[str, ...]
    screenshots: tuple[str, ...]  # 이번 실행 것만, 보관 폴더로 복사한 뒤의 경로
    net_log_path: str
    blocked: tuple[str, ...]


@dataclass(frozen=True)
class ScenarioResult:
    id: str
    files: tuple[str, ...]
    verdict: ScenarioVerdict


@dataclass(frozen=True)
class E2EJudgement:
    checks: tuple[GateCheck, ...]
    scenarios: tuple[ScenarioResult, ...]
    verdict: Literal["pass", "fail"]
    exit_code: int


def _number(scenario_id: str) -> int:
    return int(scenario_id.removeprefix("SC-"))


def scenario_ids(doc: str) -> tuple[str, ...]:
    """제목 줄(#)에 든 SC-NN. 처음 나온 순서, 중복 없이."""
    found: dict[str, None] = {}
    for line in doc.splitlines():
        if line.lstrip().startswith("#"):
            found.update(dict.fromkeys(f"SC-{n}" for n in _SC_RE.findall(line)))
    return tuple(found)


def _file_numbers(path: str, text: str) -> set[int]:
    numbers = {int(n) for n in _SC_MENTION_RE.findall(text)}
    named = _FILE_SC_RE.match(PurePosixPath(path).name)
    if named:
        numbers.add(int(named.group(1)))
    return numbers


def scenario_tests(ids: Sequence[str], files: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    """SC 마다 대응하는 E2E 테스트 파일(정렬).

    이름이 test_scNN 으로 시작하거나 내용에 SC-NN 이 있으면 대응한다. 번호는 수로 비교한다.
    """
    numbers = {path: _file_numbers(path, text) for path, text in files.items()}
    return {
        sc: tuple(sorted(p for p, found in numbers.items() if _number(sc) in found)) for sc in ids
    }


def blocked_attempts(log: str) -> tuple[str, ...]:
    """SF_NET_LOG 의 막힌 시도들 (빈 줄 제외)."""
    return tuple(line.strip() for line in log.splitlines() if line.strip())


def _scenario(sc: str, files: tuple[str, ...], run: E2ERun) -> ScenarioResult:
    if not files:
        return ScenarioResult(sc, files, "missing")
    # 실패 파일을 짚지 못했는데 pytest 가 실패했으면(수집 오류 등) 어느 SC 도 통과로 보지 않는다
    unattributed = run.exit_code != 0 and not run.failed_files
    failed = unattributed or bool(set(files) & set(run.failed_files))
    return ScenarioResult(sc, files, "fail" if failed else "pass")


def _e2e_check(run: E2ERun, scenarios: Sequence[ScenarioResult]) -> GateCheck:
    parts = [f"SC {len(scenarios)}개·테스트 {run.tests_passed}개 통과"]
    if run.tests_failed:
        parts.append(f"실패 {run.tests_failed}개")
    elif run.exit_code != 0:
        parts.append(f"pytest 종료 코드 {run.exit_code}")
    missing = [s.id for s in scenarios if s.verdict == "missing"]
    if missing:
        parts.append(f"테스트 없는 SC: {', '.join(missing)}")
    if not scenarios:
        parts.append("시나리오 문서에 SC 없음")
    if not run.screenshots:
        parts.append("이번 실행 스크린샷 없음")
    failed = (run.exit_code != 0 or run.tests_failed > 0 or bool(missing)
              or not run.screenshots or not scenarios)  # fmt: skip
    return GateCheck(CHECK_E2E, E2E_CHECK_NAME, "pytest", run.tool_version,
                     "fail" if failed else "pass", ", ".join(parts), run.output_path)  # fmt: skip


def _net_check(run: E2ERun) -> GateCheck:
    verdict: Literal["pass", "fail"] = "fail" if run.blocked else "pass"
    return GateCheck(CHECK_NET, NET_CHECK_NAME, NET_TOOL, NET_TOOL_VERSION, verdict,
                     f"외부 연결 시도 {len(run.blocked)}건", run.net_log_path)  # fmt: skip


def judge_e2e(run: E2ERun, tests: Mapping[str, tuple[str, ...]]) -> E2EJudgement:
    """검사 15(실행)·16 판정과 SC 별 결과. 하나라도 실패면 종료 1 (7-cli-spec §4)."""
    scenarios = tuple(_scenario(sc, files, run) for sc, files in tests.items())
    checks = (_net_check(run), _e2e_check(run, scenarios))
    if any(c.verdict == "fail" for c in checks):
        return E2EJudgement(checks, scenarios, "fail", EXIT_FAIL)
    return E2EJudgement(checks, scenarios, "pass", EXIT_PASS)
