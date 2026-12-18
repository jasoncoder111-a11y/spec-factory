"""T-19 백엔드 마감 관문 테스트 (sf gate backend).

관련: T-19, F-07, F-13, PRD §7.2, AC-09.7, NFR-08, BR-28, 7-cli-spec §4.
값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.store import SqliteGateRepository, open_store
from sf.gate.backend import (
    BACKEND_CHECKS,
    BackendChecks,
    GateCheck,
    ReviewNote,
    backend_exit,
    parse_review_notes,
    render_integration_guide,
    review_prompt,
)
from sf.gate.ports import ReviewerUnavailable
from sf.gate.services import (
    BackendGatePorts,
    BackendGateRequest,
    run_backend_gate,
)

COMMIT = "c0ffee" * 6 + "abcd"
NOW = datetime(2027, 1, 20, 3, 0, tzinfo=UTC)
NAMES = {1: "테스트", 5: "구조 규칙", 7: "보안 정적 분석", 8: "의존성 취약점", 10: "라이선스",
         12: "문서 동기화", 14: "엑셀 왕복"}  # fmt: skip
OPENAPI = {
    "openapi": "3.0.3",
    "paths": {
        "/api/v1/core/info": {"get": {"operationId": "core_info", "summary": "앱 정보"}},
        "/api/v1/records/": {
            "get": {"operationId": "records_list", "summary": "수강기록 목록"},
            "post": {"operationId": "records_create", "description": "수강기록 등록 | 엑셀"},
        },
    },
}
ANSWER = """검토 결과입니다.
- [SOLID] backend/apps/records/services.py:42 — RecordService 가 파일 경로를 직접 열어 고정됨
- [보안] backend/apps/records/views.py:10: 목록 API 에 권한 확인이 없음
- [보안] 엑셀 가져오기가 수식 셀을 값으로 바꾸는지 테스트 없음
- [SOLID] backend/apps/records/services.py:42 — RecordService 가 파일 경로를 직접 열어 고정됨
- [기타] 이 줄은 버린다
* [보안] `backend/apps/core/excel/views.py:133 — CSRF 직접 검사`
"""


def _checks(fail: tuple[int, ...] = (), warn: tuple[int, ...] = ()) -> tuple[GateCheck, ...]:
    def verdict(n: int) -> Any:
        return "fail" if n in fail else "warn" if n in warn else "pass"

    return tuple(
        GateCheck(n, NAMES[n], "tool", "1.0", verdict(n), "m", f"/out/check-{n:02d}.txt")
        for n in BACKEND_CHECKS
    )


# ---------------------------------------------------------------- 도메인


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (BackendChecks(_checks()), ("pass", 0)),
        (BackendChecks(_checks(warn=(14,))), ("pass", 0)),
        (BackendChecks(_checks(fail=(1,))), ("fail", 1)),
        (BackendChecks(_checks(fail=(10,)), (), ("mystery",)), ("fail", 2)),
        (BackendChecks(_checks(fail=(10,)), ("gpl-pkg",), ("mystery",)), ("fail", 1)),
        (BackendChecks(_checks(fail=(10, 12)), (), ("mystery",)), ("fail", 1)),
        (BackendChecks(_checks(fail=(10,))), ("fail", 1)),
    ],
)
def test_backend_exit(result: BackendChecks, expected: tuple[str, int]) -> None:
    """7-cli-spec §4: 0 통과, 1 실패, 2 라이선스 불명만 남음 (BR-28)."""
    assert backend_exit(result) == expected


def test_parse_review_notes() -> None:
    """형식에 맞는 줄만, 위치를 나누고, 같은 의견은 한 번만."""
    notes = parse_review_notes(ANSWER)
    assert notes == (
        ReviewNote("SOLID", "backend/apps/records/services.py:42",
                   "RecordService 가 파일 경로를 직접 열어 고정됨"),
        ReviewNote("보안", "backend/apps/records/views.py:10", "목록 API 에 권한 확인이 없음"),
        ReviewNote("보안", None, "엑셀 가져오기가 수식 셀을 값으로 바꾸는지 테스트 없음"),
        ReviewNote("보안", "backend/apps/core/excel/views.py:133", "CSRF 직접 검사"),
    )  # fmt: skip
    assert notes[0].item_text.startswith("[검토 의견·SOLID] backend/apps/records/services.py:42: ")
    assert (
        notes[2].item_text
        == "[검토 의견·보안] 엑셀 가져오기가 수식 셀을 값으로 바꾸는지 테스트 없음"
    )
    assert parse_review_notes("없음") == ()


def test_review_prompt_respects_budget() -> None:
    sources = {"b.py": "x" * 50, "a.py": "y" * 30, "c.py": "z" * 30}
    prompt, files = review_prompt(sources, 70)
    assert files == ("a.py", "c.py")
    assert "=== a.py" in prompt and "=== b.py" not in prompt
    assert "SOLID" in prompt and "OWASP" in prompt and "[보안]" in prompt


def test_integration_guide_lists_every_operation() -> None:
    """F-13: 구현에서 뽑은 OpenAPI 의 연산마다 한 줄, 공통 규칙(127.0.0.1·CSRF·오류 형식)."""
    guide = render_integration_guide("edu-record", OPENAPI, COMMIT)
    assert guide.startswith("# edu-record 화면 개발 통합 가이드")
    assert COMMIT[:12] in guide
    assert "| GET | `/api/v1/core/info` | core_info | 앱 정보 |" in guide
    assert "| POST | `/api/v1/records/` | records_create | 수강기록 등록 \\| 엑셀 |" in guide
    assert "127.0.0.1" in guide and "X-CSRFToken" in guide and "br_id" in guide
    assert "API 없음" in render_integration_guide("x", {"paths": "bad"}, COMMIT)


# ---------------------------------------------------------------- 유스케이스 (실제 SQLite)


class FakeProject:
    def __init__(self, root: Path, result: BackendChecks) -> None:
        self.root = root
        self.result = result
        self.out_dirs: list[Path] = []

    def head(self) -> str:
        return COMMIT

    def check(self, out_dir: Path) -> BackendChecks:
        self.out_dirs.append(out_dir)
        return self.result

    def sources(self) -> dict[str, str]:
        return {"backend/apps/records/services.py": "def register(): ...\n"}

    def openapi(self) -> Mapping[str, Any]:
        return OPENAPI

    def write(self, rel_path: str, text: str) -> str:
        (self.root / rel_path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel_path).write_text(text, encoding="utf-8")
        return rel_path


class FakeReviewer:
    def __init__(self, answer: str | None = ANSWER) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    @property
    def name(self) -> str:
        return "gpt-oss-20b"

    def ask(self, prompt: str, max_tokens: int) -> str:
        self.prompts.append(prompt)
        if self.answer is None:
            raise ReviewerUnavailable("127.0.0.1:8082 연결 거부")
        return self.answer


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_store(tmp_path / "factory.db")
    yield connection
    connection.close()


def _gate(conn: sqlite3.Connection, root: Path, result: BackendChecks,
          reviewer: FakeReviewer | None = None) -> Any:  # fmt: skip
    ports = BackendGatePorts(SqliteGateRepository(conn), FakeProject(root, result), reviewer)
    request = BackendGateRequest("edu-record", "RUN-20270120-1", "mac", root / "out")
    return run_backend_gate(ports, request, lambda: NOW)


def test_gate_records_run_gate_and_checks(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """7-cli-spec §4: run(kind=gate), gate_result(gate=backend), check_result 7개."""
    outcome = _gate(conn, tmp_path, BackendChecks(_checks(warn=(14,))))
    assert (outcome.verdict, outcome.exit_code) == ("pass", 0)
    run = conn.execute("SELECT kind, run_key, commit_sha, verdict, ended_at FROM run").fetchone()
    assert run == ("gate", "RUN-20270120-1", COMMIT, "pass", NOW.isoformat())
    gate = conn.execute("SELECT gate, attempt_id, commit_sha, verdict FROM gate_result").fetchone()
    assert gate == ("backend", None, COMMIT, "pass")
    rows = conn.execute("SELECT check_no, verdict, output_path FROM check_result ORDER BY check_no")
    assert [r[0] for r in rows] == list(BACKEND_CHECKS)


def test_gate_pass_writes_integration_guide(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """F-13: 통과하면 docs/frontend-integration.md."""
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()))
    assert outcome.guide_path == "docs/frontend-integration.md"
    text = (tmp_path / "docs" / "frontend-integration.md").read_text(encoding="utf-8")
    assert "records_list" in text


def test_gate_fail_writes_no_guide(conn: sqlite3.Connection, tmp_path: Path) -> None:
    outcome = _gate(conn, tmp_path, BackendChecks(_checks(fail=(12,))))
    assert (outcome.verdict, outcome.exit_code, outcome.guide_path) == ("fail", 1, None)
    assert not (tmp_path / "docs").exists()
    assert conn.execute("SELECT verdict FROM gate_result").fetchone() == ("fail",)


def test_review_notes_are_recorded_not_judged(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """AC-09.7: 검토 의견은 판정에 넣지 않고 확인 목록 후보로 남는다."""
    reviewer = FakeReviewer()
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), reviewer)
    assert outcome.verdict == "pass" and len(outcome.notes) == 4
    data = json.loads((tmp_path / "out" / "review.json").read_text(encoding="utf-8"))
    assert data["commit"] == COMMIT and data["model"] == "gpt-oss-20b"
    assert data["notes"][1] == {"area": "보안", "location": "backend/apps/records/views.py:10",
                                "text": "목록 API 에 권한 확인이 없음"}  # fmt: skip
    assert "backend/apps/records/services.py" in reviewer.prompts[0]
    assert "[검토 의견·SOLID]" in (tmp_path / "out" / "review.md").read_text(encoding="utf-8")
    assert (tmp_path / "out" / "review-answer.md").read_text(encoding="utf-8") == ANSWER


def test_reviewer_down_does_not_change_verdict(conn: sqlite3.Connection, tmp_path: Path) -> None:
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), FakeReviewer(None))
    assert outcome.verdict == "pass" and outcome.notes == ()
    assert outcome.review_error == "127.0.0.1:8082 연결 거부"


def test_empty_review_answer_is_an_error(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """생각 과정만 내고 끝난 빈 답은 의견 0건이 아니라 검토 실패로 보인다."""
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), FakeReviewer("  \n"))
    assert outcome.notes == () and outcome.review_path is None
    assert outcome.review_error is not None and "빈 답" in outcome.review_error


def test_license_unknown_only_exit_two(conn: sqlite3.Connection, tmp_path: Path) -> None:
    outcome = _gate(conn, tmp_path, BackendChecks(_checks(fail=(10,)), (), ("mystery",)))
    assert (outcome.verdict, outcome.exit_code) == ("fail", 2)


# ---------------------------------------------------------------- 명령


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    root = tmp_path / "work" / "edu-record"
    root.mkdir(parents=True)
    (root / "sf.toml").write_text('[project]\nname = "edu-record"\n', encoding="utf-8")
    monkeypatch.chdir(root)
    state: dict[str, Any] = {"result": BackendChecks(_checks()), "reviewer": FakeReviewer()}
    monkeypatch.setattr(cli, "make_backend_project",
                        lambda project: FakeProject(project.root, state["result"]))  # fmt: skip
    monkeypatch.setattr(cli, "make_gate_reviewer", lambda config: state["reviewer"])
    return state


def test_cli_gate_backend_pass(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["gate", "backend"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0].startswith("sf gate backend · edu-record · RUN-")
    assert lines[1] == f"대상 커밋: {COMMIT[:12]}"
    assert "[통과] 1 테스트 — m" in out
    assert "[주의] 검토 의견 4건 (판정 아님, backend 확인 목록으로)" in out
    assert "기록: .sf/runs/RUN-" in out
    assert "[통과] 통합 가이드를 만들었습니다: docs/frontend-integration.md" in out
    assert lines[-2:] == ["검사 7개 중 실패 0개", "다음: sf approve backend"]


def test_cli_gate_backend_fail_json(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    world["result"] = BackendChecks(_checks(fail=(5,)))
    assert cli.main(["gate", "backend", "--json", "--skip-review"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["command"] == "gate backend" and data["verdict"] == "fail"
    assert data["data"]["guide_path"] is None
    assert [c["check_no"] for c in data["data"]["checks"]] == list(BACKEND_CHECKS)
    assert data["data"]["checks"][1]["verdict"] == "fail"
    assert data["data"]["review"] == {"notes": [], "path": None, "error": None}
    assert data["next"] == "실패 출력을 보고 이슈로 고친 뒤 sf gate backend"


def test_cli_gate_backend_license_unknown(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    world["result"] = BackendChecks(_checks(fail=(10,)), (), ("mystery",))
    world["reviewer"] = FakeReviewer(None)
    assert cli.main(["gate", "backend"]) == 2
    out = capsys.readouterr().out
    assert "출력: /out/check-10.txt" in out
    assert "[주의] 검토 의견 없음 — 검토 모델 연결 실패" in out
    assert out.splitlines()[-1].startswith("다음: license-allowlist.toml")


# ---------------------------------------------------------------- 어댑터 (실제 git, 가짜 도구)


def _fake_tools(args: list[str], cwd: Path, timeout: float | None) -> Any:
    import subprocess

    from sf.adapters.process import run_in

    if args[0] == "git":
        return run_in(args, cwd, timeout)
    joined = " ".join(args)
    if "piplicenses" in joined and "--version" not in joined:
        out = json.dumps(
            [
                {"Name": "Django", "License": "BSD License"},
                {"Name": "mystery", "License": "UNKNOWN"},
                {"Name": "gplpkg", "License": "GNU General Public License v3"},
            ]
        )
    else:
        out = "1.0.0\n" if "--version" in args else "ok\n"
    return subprocess.CompletedProcess(args, 0, out, "")  # fmt: skip


class FakeInspector:
    def openapi(self) -> Mapping[str, Any]:
        return {"openapi": "3.0.3", "paths": {}, "components": {"schemas": {}}}

    def schema(self) -> list[Any]:
        return []

    def models(self) -> list[Any]:
        return []


def test_backend_gate_tools_on_template_copy(tmp_path: Path) -> None:
    """마감 관문 검사 7개만 돌고, 라이선스 분류·검토 코드·커밋·파일 쓰기가 된다."""
    from sf.adapters.backend_gate import BackendGateTools
    from sf.adapters.process import run_in
    from sf.adapters.project_files import TemplateProjectFiles

    root = tmp_path / "edu"
    TemplateProjectFiles(Path(cli.TEMPLATE_ROOT)).create(root, "edu")
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.email=sf@example.invalid", "-c", "user.name=sf", "commit", "-qm", "x"],
    ):
        run_in(["git", *args], root)  # fmt: skip
    tools = BackendGateTools(root, _fake_tools, lambda backend: FakeInspector())
    result = tools.check(tmp_path / "out")
    assert [c.check_no for c in result.checks] == list(BACKEND_CHECKS)
    assert (result.forbidden_licenses, result.unknown_licenses) == (("gplpkg",), ("mystery",))
    assert backend_exit(result) == ("fail", 1)
    assert len(tools.head()) == 40
    sources = tools.sources()
    assert "backend/apps/core/services.py" in sources
    assert not any("migrations" in p or "/tests/" in p for p in sources)
    assert tools.openapi()["openapi"] == "3.0.3"
    assert tools.write("docs/x.md", "가") == "docs/x.md"
    assert (root / "docs" / "x.md").read_text(encoding="utf-8") == "가"
