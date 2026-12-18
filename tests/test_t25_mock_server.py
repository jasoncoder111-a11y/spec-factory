"""T-25 스웨거 목 서버와 통합 가이드.

관련: T-25, F-13, AC-13.1, AC-13.2, NFR-03, 7-cli-spec §2(F-13 은 sf run 의 fe 이슈에서 목 서버).
값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import shutil
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.mock_server import MOCK_HOST, PrismMock, port_open
from sf.gate.backend import render_integration_guide
from sf.production.ports import MockUnavailable
from sf.production.services import run_issue
from tests.test_t14_run import NOW, World, _clock, _request, _world
from tests.test_t14_run import project as project  # noqa: F401  (fixture)

TEMPLATE_SWAGGER = Path(__file__).resolve().parents[1] / "templates/project/docs/7-swagger.json"


@dataclass
class FakeMock:
    """start·stop 호출을 기록한다. broken 이면 못 띄운다."""

    broken: bool = False
    calls: list[str] = field(default_factory=list)

    def start(self, log: Path) -> str:
        self.calls.append("start")
        if self.broken:
            raise MockUnavailable("prism 명령이 없습니다")
        return "http://127.0.0.1:4010"

    def stop(self) -> None:
        self.calls.append("stop")


# ---------------------------------------------------------------- sf run 과 목 서버


def test_fe_issue_starts_mock_and_tells_agent(tmp_path: Path) -> None:
    """F-13: fe 이슈를 도는 동안 목 서버를 띄우고, 에이전트 프롬프트에 주소와 가이드를 적는다."""
    mock = FakeMock()
    world = _world(tmp_path, gate=[True], backend_approved=True, mock=mock)
    outcome = run_issue(world.ports(), _request(tmp_path, number=13), _clock)
    assert outcome.verdict == "pass"
    assert (outcome.mock_url, mock.calls) == ("http://127.0.0.1:4010", ["start", "stop"])
    prompts = [prompt for _, prompt in world.agent.calls]
    assert all("목 서버: http://127.0.0.1:4010" in p for p in prompts)
    assert all("docs/frontend-integration.md" in p for p in prompts)


def test_be_issue_does_not_start_mock(tmp_path: Path) -> None:
    mock = FakeMock()
    world = _world(tmp_path, gate=[True], mock=mock)
    outcome = run_issue(world.ports(), _request(tmp_path, number=11), _clock)
    assert (outcome.mock_url, mock.calls) == (None, [])
    assert not any("목 서버" in prompt for _, prompt in world.agent.calls)


def test_mock_failure_is_reported_and_issue_continues(tmp_path: Path) -> None:
    mock = FakeMock(broken=True)
    world = _world(tmp_path, gate=[True], backend_approved=True, mock=mock)
    outcome = run_issue(world.ports(), _request(tmp_path, number=13), _clock)
    assert outcome.verdict == "pass"
    assert (outcome.mock_url, outcome.mock_error) == (None, "prism 명령이 없습니다")
    assert mock.calls == ["start"]


def test_mock_is_stopped_when_agent_loop_raises(tmp_path: Path) -> None:
    mock = FakeMock()
    world = _world(tmp_path, gate=[True], backend_approved=True, mock=mock)

    world.agent.fail_roles = ()
    world.gate.verdicts = []  # 관문이 판정 없이 IndexError 로 끝난다
    with pytest.raises(IndexError):
        run_issue(world.ports(), _request(tmp_path, number=13), _clock)
    assert mock.calls == ["start", "stop"]


# ---------------------------------------------------------------- Prism 어댑터


def test_prism_mock_refuses_without_tool_spec_or_free_port(tmp_path: Path) -> None:
    log = tmp_path / "mock.log"
    with pytest.raises(MockUnavailable, match="prism 명령이 없습니다"):
        PrismMock(tmp_path, which=lambda _: None).start(log)
    with pytest.raises(MockUnavailable, match="7-swagger.json 가 없습니다"):
        PrismMock(tmp_path, which=lambda _: "/bin/prism").start(log)
    (tmp_path / "docs").mkdir()
    shutil.copy2(TEMPLATE_SWAGGER, tmp_path / "docs" / "7-swagger.json")
    busy = PrismMock(tmp_path, which=lambda _: "/bin/prism", probe=lambda *_: True)
    with pytest.raises(MockUnavailable, match="이미 다른 프로그램"):
        busy.start(log)


def test_prism_mock_reports_process_that_exits(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    shutil.copy2(TEMPLATE_SWAGGER, tmp_path / "docs" / "7-swagger.json")
    false = shutil.which("false") or "/usr/bin/false"
    mock = PrismMock(tmp_path, port=45999, which=lambda _: false, probe=lambda *_: False)
    with pytest.raises(MockUnavailable, match="Prism 이 뜨지 않았습니다"):
        mock.start(tmp_path / "mock.log")
    mock.stop()


@pytest.mark.skipif(shutil.which("prism") is None, reason="Prism 이 설치되지 않음")
def test_prism_mock_serves_template_swagger_on_localhost(tmp_path: Path) -> None:
    """AC-13.1: 로컬 파일만으로 127.0.0.1 에서 뜨고, 스웨거 예시대로 답하고, 끄면 포트가 닫힌다."""
    (tmp_path / "docs").mkdir()
    shutil.copy2(TEMPLATE_SWAGGER, tmp_path / "docs" / "7-swagger.json")
    mock = PrismMock(tmp_path, port=45010)
    url = mock.start(tmp_path / "mock.log")
    try:
        assert url == f"http://{MOCK_HOST}:45010"
        with pytest.raises(urllib.error.HTTPError) as info:
            urllib.request.urlopen(f"{url}/api/v1/core/imports", timeout=5)  # noqa: S310
        assert info.value.code == 405  # 스웨거에 GET 이 없는 경로
    finally:
        mock.stop()
    assert not port_open(MOCK_HOST, 45010)


# ---------------------------------------------------------------- 통합 가이드 (AC-13.2)


def _swagger_operations(swagger: dict[str, Any]) -> set[tuple[str, str, str]]:
    return {
        (method.upper(), path, op["operationId"])
        for path, item in swagger["paths"].items()
        for method, op in item.items()
        if isinstance(op, dict) and "operationId" in op
    }


def _guide_operations(guide: str) -> set[tuple[str, str, str]]:
    rows = [line.split("|")[1:4] for line in guide.splitlines() if line.startswith("| ")]
    cells = {(m.strip(), p.strip().strip("`"), o.strip()) for m, p, o in rows}
    return {c for c in cells if c[0] not in ("메서드", "---")}


def test_guide_endpoints_match_swagger() -> None:
    """AC-13.2: 가이드의 API 목록(메서드·경로·operationId)이 7-swagger.json 과 같다."""
    swagger = json.loads(TEMPLATE_SWAGGER.read_text(encoding="utf-8"))
    guide = render_integration_guide("edu", swagger, "c" * 40)
    assert _guide_operations(guide) == _swagger_operations(swagger)
    assert len(_swagger_operations(swagger)) >= 3


def _approve_backend(world: World) -> None:
    world.conn.execute(
        "INSERT INTO approval (id, created_at, stage, target_kind, target_ref, target_hash,"
        " approver, decision, decided_at) VALUES ('a', ?, 'backend', 'commit', 'c', 'c',"
        " '이품질', 'approved', ?)",
        (NOW.isoformat(), NOW.isoformat()),
    )
    world.conn.commit()


@pytest.mark.parametrize(
    ("broken", "line"),
    [
        (False, "[통과] 스웨거 목 서버 http://127.0.0.1:4010 (docs/7-swagger.json)"),
        (True, "[주의] 목 서버를 띄우지 못함: prism 명령이 없습니다"),
    ],
)
def test_cli_run_fe_shows_mock_line(
    project: World,
    capsys: pytest.CaptureFixture[str],
    broken: bool,
    line: str,  # noqa: F811
) -> None:
    _approve_backend(project)
    project.mock = FakeMock(broken=broken)
    assert cli.main(["run", "13"]) == 0
    assert line in capsys.readouterr().out
