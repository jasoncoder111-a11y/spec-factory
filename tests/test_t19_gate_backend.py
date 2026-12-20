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
    split_sources,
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


def test_split_sources_respects_budget() -> None:
    """전체 상한을 넘는 파일은 묶음에서 빠지고, 빠진 이름이 남는다."""
    sources = {"b.py": "x" * 50, "a.py": "y" * 30, "c.py": "z" * 30}
    batches, over = split_sources(sources, 70, 70)
    assert [list(b) for b in batches] == [["a.py", "c.py"]] and over == ("b.py",)
    prompt = review_prompt(batches[0])
    assert "=== a.py" in prompt and "=== b.py" not in prompt
    assert "SOLID" in prompt and "OWASP" in prompt and "[보안]" in prompt


def test_split_sources_big_file_is_its_own_batch() -> None:
    """파일을 자르지 않는다. 묶음 크기보다 큰 파일은 혼자 한 묶음이다."""
    sources = {"a.py": "a" * 4, "b.py": "b" * 25, "c.py": "c" * 4, "d.py": "d" * 6, "e.py": "e"}
    batches, over = split_sources(sources, 100, 10)
    assert [list(b) for b in batches] == [["a.py"], ["b.py"], ["c.py", "d.py"], ["e.py"]]
    assert over == ()
    assert split_sources({}, 100, 10) == ((), ())


def test_split_sources_keeps_business_code_before_the_common_app() -> None:
    """상한이 모자라면 공통 앱이 빠지고 업무 코드가 남는다 (T-21 시범에서 거꾸로였다)."""
    core, loans = "backend/apps/core/services.py", "backend/apps/loans/services.py"
    batches, over = split_sources({core: "c" * 30, loans: "l" * 30}, 50, 50)
    assert [list(b) for b in batches] == [[loans]] and over == (core,)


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


ONE_SOURCE = {"backend/apps/records/services.py": "def register(): ...\n"}
# 10,000자씩이라 묶음(15,000자) 하나에 파일 하나가 들어간다.
THREE_SOURCES = dict.fromkeys(("a.py", "b.py", "c.py"), "x" * 10_000)


class FakeProject:
    def __init__(self, root: Path, result: BackendChecks,
                 sources: dict[str, str] | None = None) -> None:  # fmt: skip
        self.root = root
        self.result = result
        self._sources = ONE_SOURCE if sources is None else sources
        self.out_dirs: list[Path] = []

    def head(self) -> str:
        return COMMIT

    def check(self, out_dir: Path) -> BackendChecks:
        self.out_dirs.append(out_dir)
        return self.result

    def sources(self) -> dict[str, str]:
        return self._sources

    def openapi(self) -> Mapping[str, Any]:
        return OPENAPI

    def write(self, rel_path: str, text: str) -> str:
        (self.root / rel_path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel_path).write_text(text, encoding="utf-8")
        return rel_path


class FakeReviewer:
    """묻는 차례대로 answers 를 준다(마지막 답은 되풀이). None 은 서버 연결 실패."""

    def __init__(self, *answers: str | None) -> None:
        self.answers = answers or (ANSWER,)
        self.prompts: list[str] = []

    @property
    def name(self) -> str:
        return "gpt-oss-20b"

    def ask(self, prompt: str, max_tokens: int) -> str:
        self.prompts.append(prompt)
        answer = self.answers[min(len(self.prompts), len(self.answers)) - 1]
        if answer is None:
            raise ReviewerUnavailable("127.0.0.1:8082 연결 거부")
        return answer


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_store(tmp_path / "factory.db")
    yield connection
    connection.close()


def _gate(conn: sqlite3.Connection, root: Path, result: BackendChecks,
          reviewer: FakeReviewer | None = None,
          sources: dict[str, str] | None = None) -> Any:  # fmt: skip
    project = FakeProject(root, result, sources)
    ports = BackendGatePorts(SqliteGateRepository(conn), project, reviewer)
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
    assert (tmp_path / "out" / "review-answer-01.md").read_text(encoding="utf-8") == ANSWER
    assert data["partial"] is False and data["skipped"] == []


def test_reviewer_down_does_not_change_verdict(conn: sqlite3.Connection, tmp_path: Path) -> None:
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), FakeReviewer(None))
    assert outcome.verdict == "pass" and outcome.notes == ()
    assert outcome.review_error == "127.0.0.1:8082 연결 거부"


def test_empty_review_answer_is_an_error(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """생각 과정만 내고 끝난 빈 답은 의견 0건이 아니라 검토 실패로 보인다."""
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), FakeReviewer("  \n"))
    assert outcome.notes == () and outcome.review_path is None
    assert outcome.review_error is not None and "빈 답" in outcome.review_error


def _out(root: Path, name: str) -> str:
    return (root / "out" / name).read_text(encoding="utf-8")


def test_review_batches_are_merged_without_duplicates(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """묶음마다 차례로 묻고 의견을 합친다. 같은 의견은 한 번, 질문과 답은 묶음별로 남는다."""
    same = "- [보안] 권한 확인이 없음\n"
    reviewer = FakeReviewer(same + "- [SOLID] a.py:1 — 가", "없음", same + "- [SOLID] c.py:3 — 나")
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), reviewer, THREE_SOURCES)
    assert [n.text for n in outcome.notes] == ["권한 확인이 없음", "가", "나"]
    assert outcome.review_skipped == () and outcome.review_error is None
    assert len(reviewer.prompts) == 3
    for no, name in enumerate(THREE_SOURCES, start=1):
        assert _out(tmp_path, f"review-prompt-{no:02d}.md") == reviewer.prompts[no - 1]
        assert f"=== {name}\n" in reviewer.prompts[no - 1]
    assert _out(tmp_path, "review-answer-02.md") == "없음"
    assert "검토하지 않은 파일" not in _out(tmp_path, "review.md")


def test_empty_batch_keeps_other_notes(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """한 묶음이 빈 답이어도 나머지 의견은 살고, 못 본 파일이 기록에 남는다."""
    reviewer = FakeReviewer("- [SOLID] a.py:1 — 가", " \n", "- [보안] c.py:3 — 나")
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), reviewer, THREE_SOURCES)
    assert outcome.verdict == "pass" and outcome.review_error is None
    assert [n.text for n in outcome.notes] == ["가", "나"]
    assert [s.path for s in outcome.review_skipped] == ["b.py"]
    data = json.loads(_out(tmp_path, "review.json"))
    assert data["partial"] is True and data["commit"] == COMMIT and len(data["notes"]) == 2
    assert [s["path"] for s in data["skipped"]] == ["b.py"] and "빈 답" in data["skipped"][0][
        "reason"
    ]
    read, skipped = _out(tmp_path, "review.md").split("## 검토하지 않은 파일")
    assert "일부만 검토" in read and "`a.py`" in read and "`b.py`" not in read
    assert "`b.py`" in skipped and "빈 답" in skipped


def test_partial_review_without_notes_is_not_clean(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    reviewer = FakeReviewer("없음", "", "없음")
    _gate(conn, tmp_path, BackendChecks(_checks()), reviewer, THREE_SOURCES)
    review = _out(tmp_path, "review.md")
    assert "\n- 없음\n" not in review and "읽은 파일에서는 없음" in review


def test_server_down_stops_remaining_batches(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """서버가 끊기면 남은 묶음을 묻지 않고, 앞 묶음의 의견은 남긴다."""
    reviewer = FakeReviewer("- [SOLID] a.py:1 — 가", None)
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), reviewer, THREE_SOURCES)
    assert len(reviewer.prompts) == 2
    assert [n.text for n in outcome.notes] == ["가"] and outcome.review_error is None
    assert [s.path for s in outcome.review_skipped] == ["b.py", "c.py"]
    assert "연결 거부" in outcome.review_skipped[1].reason
    assert (tmp_path / "out" / "review-prompt-02.md").is_file()
    assert not (tmp_path / "out" / "review-answer-02.md").exists()


def test_all_batches_empty_is_an_error(conn: sqlite3.Connection, tmp_path: Path) -> None:
    reviewer = FakeReviewer("")
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), reviewer, THREE_SOURCES)
    assert outcome.verdict == "pass" and len(reviewer.prompts) == 3
    assert outcome.notes == () and outcome.review_path is None
    assert outcome.review_error.count("빈 답") == 1
    assert _out(tmp_path, "review-answer-03.md") == ""
    assert not (tmp_path / "out" / "review.json").exists()


def test_over_budget_file_is_listed(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """전체 상한 때문에 빠진 파일도 조용히 사라지지 않는다."""
    sources = {"big.py": "x" * 60_001, "small.py": "y"}
    reviewer = FakeReviewer("없음")
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), reviewer, sources)
    assert len(reviewer.prompts) == 1 and [s.path for s in outcome.review_skipped] == ["big.py"]
    skipped = _out(tmp_path, "review.md").split("## 검토하지 않은 파일")[1]
    assert "`big.py`" in skipped and "60,000자" in skipped


@pytest.mark.parametrize(
    ("sources", "reason"), [({"big.py": "x" * 60_001}, "60,000자"), ({}, "검토할 코드")]
)
def test_nothing_to_review_is_an_error(
    conn: sqlite3.Connection, tmp_path: Path, sources: dict[str, str], reason: str
) -> None:
    """물을 코드가 없으면 의견 0건이 아니라 검토하지 못한 것으로 남긴다."""
    reviewer = FakeReviewer()
    outcome = _gate(conn, tmp_path, BackendChecks(_checks()), reviewer, sources)
    assert reviewer.prompts == [] and outcome.review_path is None
    assert reason in outcome.review_error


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
    state: dict[str, Any] = {"result": BackendChecks(_checks()), "reviewer": FakeReviewer(),
                             "sources": None}  # fmt: skip
    monkeypatch.setattr(cli, "make_backend_project",
                        lambda project: FakeProject(project.root, state["result"],
                                                    state["sources"]))  # fmt: skip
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


def test_cli_gate_backend_partial_review(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """일부만 검토하면 화면과 JSON 에 못 본 파일과 까닭이 보이고 종료 코드는 그대로다."""
    world["sources"] = THREE_SOURCES
    world["reviewer"] = FakeReviewer("없음", None)
    assert cli.main(["gate", "backend"]) == 0
    out = capsys.readouterr().out
    assert "[주의] 검토 의견 0건 — 일부만 검토함, 검토하지 않은 파일 2개 (판정 아님" in out
    assert "검토하지 않음(127.0.0.1:8082 연결 거부): b.py, c.py" in out
    world["reviewer"] = FakeReviewer("없음", None)
    assert cli.main(["gate", "backend", "--json"]) == 0
    review = json.loads(capsys.readouterr().out)["data"]["review"]
    assert [s["path"] for s in review["skipped"]] == ["b.py", "c.py"]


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
    assert data["data"]["review"] == {
        "notes": [], "path": None, "error": None, "skipped": []}  # fmt: skip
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
