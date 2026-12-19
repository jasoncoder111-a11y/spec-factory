"""T-32 sf status <번호> 이슈 상세 테스트 (공장 DB 만 읽음, GitHub 호출 없음).

관련: T-32, F-14, AC-14.2, WF-F06, SC-03.4, NFR-15, 7-cli-spec §1·§6.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import sf.cli
from sf.adapters.store import open_store
from sf.cli import main

PKG = "edu-record"
PLAN = """\
# 지어낸 실행계획

- [ ] T-01 모델 만들기
  관련: F-02, BR-05 · 의존: 없음 · 영역: db · 복잡도: 중
  - [ ] 마이그레이션이 통과한다
- [ ] T-02 보수 교육 대상 선정
  관련: F-03, AC-03.1 · 의존: T-01 · 영역: be · 복잡도: 상
  - [ ] 대상이 선정된다
- [ ] T-03 선정 결과 API
  관련: F-04 · 의존: T-02 · 영역: be · 복잡도: 중
  - [ ] 목록 API가 응답한다
"""
T0 = "2027-01-12T09:00:00Z"
RUN_KEY = "RUN-20270112-1"


def _db(tmp_path: Path) -> sqlite3.Connection:
    return open_store(tmp_path / "state" / "factory.db")


def _issue(conn: sqlite3.Connection, row: tuple[str, str, int | None, str, str, str]) -> None:
    issue_id, key, number, title, area, state = row
    conn.execute(
        "INSERT INTO issue (id, created_at, package_id, task_key, github_number, title, area,"
        " state, retry_count, branch) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (issue_id, T0, "pkg-1", key, number, title, area, state, 3 if state == "needs_human"
         else 0, f"feature-{number}" if number else None),
    )  # fmt: skip


def _attempt(
    conn: sqlite3.Connection, root: Path, seq: int, failed: list[tuple[int, str, str]]
) -> None:
    """이슈 12 의 구현 시도 하나와 관문 결과. failed = (검사 번호, 이름, 지표)."""
    folder = root / ".sf" / "runs" / RUN_KEY / "12" / f"attempt-{seq}"
    folder.mkdir(parents=True)
    for name in ("implement-prompt.md", "implement-response.md", "gate.json"):
        (folder / name).write_text("지어낸 기록\n", encoding="utf-8")
    attempt_id = f"att-{seq}"
    conn.execute(
        "INSERT INTO attempt (id, created_at, issue_id, seq, role, author, model_profile_id,"
        " prompt_version, prompt_path, response_path, outcome, counted, started_at, ended_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (attempt_id, T0, "iss-12", seq, "implement", "agent", "mp-1", "p1",
         str(folder / "implement-prompt.md"), str(folder / "implement-response.md"),
         "fail", 1, T0, T0),
    )  # fmt: skip
    gate_id = f"gate-{seq}"
    conn.execute(
        "INSERT INTO gate_result (id, created_at, run_id, attempt_id, gate, commit_sha, verdict)"
        " VALUES (?,?,?,?,?,?,?)",
        (gate_id, T0, "run-1", attempt_id, "issue", f"c{seq}", "fail"),
    )
    passed = (1, "형식", "ruff", "0.6", "pass", None)
    rows = [passed] + [(no, name, "pytest", "8", "fail", metric) for no, name, metric in failed]
    for no, name, tool, version, verdict, metric in rows:
        conn.execute(
            "INSERT INTO check_result (id, created_at, gate_result_id, check_no, check_name,"
            " tool, tool_version, verdict, metric, output_path) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (f"{gate_id}-{no}", T0, gate_id, no, name, tool, version, verdict, metric,
             str(folder / f"check-{no}.log")),
        )  # fmt: skip


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """사람 필요 이슈 #12(시도 3회), 그 뒤에 멈춘 #13, 번호 없는 T-01 이 있는 프로젝트."""
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    root = tmp_path / "work" / PKG
    (root / "docs").mkdir(parents=True)
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    (root / "docs" / "8-plan.md").write_text(PLAN, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    conn = _db(tmp_path)
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES (?,?,?,?)",
        ("pkg-1", T0, PKG, str(root)),
    )
    conn.execute(
        "INSERT INTO model_profile (id, created_at, name, model_hash, quantization,"
        " context_length, sampling, license, model_card_path) VALUES (?,?,?,?,?,?,?,?,?)",
        ("mp-1", T0, "qwen", "h", "q4", 32768, "{}", "Apache-2.0", "card.md"),
    )
    conn.execute(
        "INSERT INTO run (id, created_at, run_key, kind, device, started_at) VALUES (?,?,?,?,?,?)",
        ("run-1", T0, RUN_KEY, "run", "mac", T0),
    )
    _issue(conn, ("iss-01", "T-01", None, "모델 만들기", "db", "done"))
    _issue(conn, ("iss-12", "T-02", 12, "보수 교육 대상 선정", "be", "needs_human"))
    _issue(conn, ("iss-13", "T-03", 13, "선정 결과 API", "be", "waiting"))
    conn.execute(
        "INSERT INTO issue_dependency (issue_id, depends_on_id) VALUES (?, ?)",
        ("iss-13", "iss-12"),
    )
    _attempt(conn, root, 1, [(9, "테스트", "test_due_soon_boundary")])
    _attempt(conn, root, 2, [(13, "테스트 보호", "단언 약화")])
    _attempt(conn, root, 3, [(9, "테스트", "test_due_soon_boundary")])
    conn.close()
    return root


def _lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.strip()]


def test_detail_shows_issue_related_ids_and_attempts(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-32, AC-14.2, WF-F06: 첫 줄, 이슈 줄(번호·영역·제목·상태·브랜치), 관련 ID, 시도별 실패."""

    def boom() -> None:
        raise AssertionError("status 는 GitHub 를 부르지 않는다")

    monkeypatch.setattr(sf.cli, "make_issue_tracker", boom)
    code = main(["status", "12", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    text = "\n".join(lines)
    assert code == 0
    assert lines[0].startswith(f"sf status · {PKG} · RUN-")
    assert "#12 [BE] 보수 교육 대상 선정 · 사람 필요 · feature-12" in lines
    assert "관련: F-03, AC-03.1" in lines
    attempt_rows = [line for line in lines if line.split()[0] in {"1", "2", "3"}]
    assert len(attempt_rows) == 3
    assert all("구현" in row and "실패" in row for row in attempt_rows)
    assert "테스트: test_due_soon_boundary" in attempt_rows[0]
    assert "테스트 보호: 단언 약화" in attempt_rows[1]
    assert "형식" not in text  # 통과한 검사는 보이지 않는다
    assert lines[-1].startswith("다음:")


def test_detail_points_to_last_attempt_folder_with_files(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-32, AC-14.2: 마지막 시도 폴더 .sf/runs/<RUN-ID>/<이슈>/attempt-<n>/ 와 그 파일."""
    assert main(["status", "12", "--project", str(project)]) == 0
    lines = _lines(capsys.readouterr().out)
    detail = next(line for line in lines if line.startswith("자세히:"))
    assert f".sf/runs/{RUN_KEY}/12/attempt-3/" in detail
    for name in ("implement-prompt.md", "implement-response.md", "gate.json"):
        assert name in detail


def test_detail_lists_blocked_dependents_and_human_next_step(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-32, WF-F06, SC-03.4: 사람 필요 이슈는 멈춘 후행 이슈와 --human 재실행 안내를 보인다."""
    assert main(["status", "12", "--project", str(project)]) == 0
    lines = _lines(capsys.readouterr().out)
    assert "멈춘 이슈: #13" in lines
    assert "sf run 12 --human" in lines[-1]


def test_detail_finds_local_issue_by_task_key(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-32, F-14: GitHub 번호가 없는 로컬 이슈는 작업 번호(T-01)로 찾는다. 시도가 없으면 없음."""
    assert main(["status", "T-01", "--project", str(project)]) == 0
    lines = _lines(capsys.readouterr().out)
    assert "#T-01 [DB] 모델 만들기 · 완료" in lines
    assert "관련: F-02, BR-05" in lines
    assert "시도  없음" in lines


def test_unknown_issue_is_usage_error(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """T-32, NFR-15: 없는 이슈 번호는 [실패] 와 종료 코드 3, 다음: sf status."""
    code = main(["status", "99", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    assert code == 3
    assert any(line.startswith("[실패]") and "99" in line for line in lines)
    assert lines[-1] == "다음: sf status"


def test_detail_json_has_issue_attempts(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """T-32, NFR-15, 7-cli-spec §6: --json 은 sf.v1 봉투, data.issue 에 시도별 실패 검사와 폴더."""
    code = main(["status", "12", "--json", "--project", str(project)])
    envelope = json.loads(capsys.readouterr().out)
    assert code == 0
    assert envelope["schema"] == "sf.v1"
    issue = envelope["data"]["issue"]
    assert issue["number"] == 12
    assert issue["state"] == "needs_human"
    assert issue["related"] == ["F-03", "AC-03.1"]
    assert issue["blocked"] == ["13"]
    assert [a["seq"] for a in issue["attempts"]] == [1, 2, 3]
    second = issue["attempts"][1]
    assert second["role"] == "implement"
    assert second["outcome"] == "fail"
    assert second["failed"] == [{"check_no": 13, "name": "테스트 보호", "metric": "단언 약화"}]
    assert second["folder"].endswith(f".sf/runs/{RUN_KEY}/12/attempt-2")
