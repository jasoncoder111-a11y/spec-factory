"""T-13 sf plan·sf sync·sf status 명령 테스트 (가짜 IssueTracker, 실제 gh 호출 없음).

관련: T-13, F-05, AC-05.1~05.5, F-14, AC-14.1, WF-F05, BR-05, NFR-15, 7-cli-spec §1·§6.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import sf.cli
from sf.adapters.process import run_in
from sf.adapters.store import open_store
from sf.cli import main
from sf.production.ports import TrackerUnavailable

PKG = "edu-record"
PLAN = """\
# 지어낸 실행계획

- [ ] T-01 모델 만들기
  관련: F-02, BR-05 · 의존: 없음 · 영역: db · 복잡도: 중
  - [ ] 마이그레이션이 통과한다
- [ ] T-02 API 만들기
  관련: F-03, AC-03.1 · 의존: T-01 · 영역: be · 복잡도: 상
  - [ ] 목록 API가 응답한다
"""


class FakeTracker:
    """메모리 IssueTracker."""

    def __init__(self, down: bool = False) -> None:
        self.issues: dict[int, str] = {}
        self.down = down

    def create_issue(self, title: str, body: str, labels: list[str]) -> int:
        if self.down:
            raise TrackerUnavailable("연결 불가")
        number = 10 + len(self.issues)
        self.issues[number] = "open"
        return number

    def issue_state(self, number: int) -> str:
        if self.down:
            raise TrackerUnavailable("연결 불가")
        return self.issues[number]

    def close_issue(self, number: int) -> None:
        self.issues[number] = "closed"


def _db(tmp_path: Path) -> sqlite3.Connection:
    return open_store(tmp_path / "state" / "factory.db")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """sf.toml·8-plan.md 가 있는 프로젝트 폴더. 패키지·승인·점검 통과 기록을 DB 에 넣는다."""
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    root = tmp_path / "work" / PKG
    (root / "docs").mkdir(parents=True)
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    (root / "docs" / "8-plan.md").write_text(PLAN, encoding="utf-8")
    # GitHub 프로젝트처럼 origin 원격을 둔다 (원격이 없으면 sf sync 는 로컬 모드)
    run_in(["git", "init", "-q", "--bare", str(tmp_path / "origin.git")], tmp_path)
    run_in(["git", "init", "-q", "-b", "main"], root)
    run_in(["git", "remote", "add", "origin", str(tmp_path / "origin.git")], root)
    monkeypatch.chdir(tmp_path)
    conn = _db(tmp_path)
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES (?,?,?,?)",
        ("pkg-1", "2027-01-04T09:00:00Z", PKG, str(root)),
    )
    conn.execute(
        "INSERT INTO spec_document (id, created_at, package_id, kind, version, path,"
        " content_hash, status) VALUES (?,?,?,?,?,?,?,?)",
        (
            "doc-plan",
            "2027-01-04T09:00:00Z",
            "pkg-1",
            "plan",
            "v1",
            "docs/8-plan.md",
            "h",
            "approved",
        ),
    )
    conn.execute(
        "INSERT INTO spec_check (id, created_at, package_id, package_hash, verdict,"
        " violation_count, report_path) VALUES (?,?,?,?,?,?,?)",
        ("chk-1", "2027-01-10T09:00:00Z", "pkg-1", "h", "pass", 0, "r.json"),
    )
    conn.close()
    return root


def _lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.strip()]


def _issue_rows(tmp_path: Path) -> list[tuple[str, int | None]]:
    conn = _db(tmp_path)
    cur = conn.execute("SELECT task_key, github_number FROM issue ORDER BY task_key")
    result = [(str(a), b) for a, b in cur.fetchall()]
    conn.close()
    return result


def test_plan_creates_issues_with_header_verdict_and_next(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-13, AC-05.1, NFR-15: 종료 0, 첫 줄 'sf plan · 프로젝트 · RUN-', [통과], 마지막 줄 다음:."""
    tracker = FakeTracker()
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: tracker)
    code = main(["plan", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    assert code == 0
    assert lines[0].startswith(f"sf plan · {PKG} · RUN-")
    assert any(line.startswith("[통과]") for line in lines)
    assert lines[-1].startswith("다음:")
    assert len(tracker.issues) == 2
    assert [k for k, _ in _issue_rows(tmp_path)] == ["T-01", "T-02"]


def test_plan_finds_project_from_current_folder_upwards(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-13, 7-cli-spec §1.3: --project 없이 하위 폴더에서 sf.toml 을 위로 찾는다."""
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker())
    sub = project / "docs"
    monkeypatch.chdir(sub)
    assert main(["plan"]) == 0
    assert len(_issue_rows(tmp_path)) == 2


def test_plan_rerun_does_not_duplicate(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-13, AC-05.1, AC-05.3: 두 번 돌려도 이슈·행이 2개."""
    tracker = FakeTracker()
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: tracker)
    assert main(["plan", "--project", str(project)]) == 0
    assert main(["plan", "--project", str(project)]) == 0
    assert len(tracker.issues) == 2
    assert len(_issue_rows(tmp_path)) == 2


def test_plan_dry_run_creates_nothing(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-13, 7-cli-spec --dry-run: 종료 0, 이슈도 행도 만들지 않는다."""
    tracker = FakeTracker()
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: tracker)
    assert main(["plan", "--dry-run", "--project", str(project)]) == 0
    assert tracker.issues == {}
    assert _issue_rows(tmp_path) == []


def test_plan_no_github_makes_local_rows_without_calling_tracker(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-13, AC-05.4: --no-github 면 어댑터를 만들지 않고 번호 없는 행만 만든다."""

    def boom() -> FakeTracker:
        raise AssertionError("GitHub 단계를 건너뛰어야 한다")

    monkeypatch.setattr(sf.cli, "make_issue_tracker", boom)
    assert main(["plan", "--no-github", "--project", str(project)]) == 0
    assert _issue_rows(tmp_path) == [("T-01", None), ("T-02", None)]


def test_plan_github_down_warns_with_exit_0_and_local_rows(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-13, AC-05.4: 연결이 끊겨 있으면 [주의]를 내고 종료 0, 로컬 행은 만든다."""
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker(down=True))
    code = main(["plan", "--project", str(project)])
    out = capsys.readouterr().out
    assert code == 0
    assert "[주의]" in out
    assert _issue_rows(tmp_path) == [("T-01", None), ("T-02", None)]


def test_plan_spec_check_failed_exits_3_without_issues(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-13, BR-05: 최신 점검이 실패면 종료 3, [실패], 다음: sf check, 이슈 없음."""
    conn = _db(tmp_path)
    conn.execute(
        "INSERT INTO spec_check (id, created_at, package_id, package_hash, verdict,"
        " violation_count, report_path) VALUES (?,?,?,?,?,?,?)",
        ("chk-2", "2027-01-11T09:00:00Z", "pkg-1", "h", "fail", 2, "r.json"),
    )
    conn.close()
    tracker = FakeTracker()
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: tracker)
    code = main(["plan", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    assert code == 3
    assert any(line.startswith("[실패]") for line in lines)
    assert lines[-1].startswith("다음:")
    assert "sf check" in lines[-1]
    assert tracker.issues == {}
    assert _issue_rows(tmp_path) == []


def test_plan_not_approved_exits_3(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-13, 7-cli-spec: 실행계획 미승인이면 종료 3, 다음: sf approve plan."""
    conn = _db(tmp_path)
    conn.execute("UPDATE spec_document SET status = 'draft' WHERE kind = 'plan'")
    conn.close()
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker())
    code = main(["plan", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    assert code == 3
    assert any(line.startswith("[실패]") for line in lines)
    assert "sf approve plan" in lines[-1]
    assert _issue_rows(tmp_path) == []


def test_plan_json_envelope_is_sf_v1(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-13, NFR-15, 7-cli-schema.json: --json 은 sf.v1 봉투 한 개."""
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker())
    code = main(["plan", "--json", "--project", str(project)])
    envelope = json.loads(capsys.readouterr().out)
    assert code == 0
    assert envelope["schema"] == "sf.v1"
    assert envelope["command"] == "plan"
    assert envelope["project"] == PKG
    assert envelope["verdict"] == "pass"
    assert envelope["exit_code"] == 0
    assert envelope["next"]


def test_sync_is_idempotent_and_exits_0(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-13, AC-05.5: 로컬 행 → sync 로 이슈 생성. 반복해도 종료 0, 이슈 수와 DB 같음."""
    tracker = FakeTracker()
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: tracker)
    assert main(["plan", "--no-github", "--project", str(project)]) == 0
    capsys.readouterr()
    assert main(["sync", "--project", str(project)]) == 0
    first_rows = _issue_rows(tmp_path)
    out = capsys.readouterr().out
    assert _lines(out)[0].startswith(f"sf sync · {PKG} · RUN-")
    assert _lines(out)[-1].startswith("다음:")
    assert main(["sync", "--project", str(project)]) == 0
    assert len(tracker.issues) == 2
    assert _issue_rows(tmp_path) == first_rows
    assert all(n is not None for _, n in first_rows)


def test_sync_conflict_exits_1_and_lists_task(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-13, AC-05.5, 7-cli-spec: GitHub 만 닫힌 이슈는 종료 1, 충돌 목록에 T-01 표시."""
    tracker = FakeTracker()
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: tracker)
    assert main(["plan", "--project", str(project)]) == 0
    number = dict(_issue_rows(tmp_path))["T-01"]
    assert number is not None
    tracker.issues[number] = "closed"
    capsys.readouterr()
    code = main(["sync", "--project", str(project)])
    out = capsys.readouterr().out
    assert code == 1
    assert "[실패]" in out
    assert "T-01" in out
    assert _lines(out)[-1].startswith("다음:")


def test_sync_github_unavailable_exits_3(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-13, NFR-15, 7-cli-spec §1.1: GitHub 연결이 끊기면 조건을 갖추고 다시 실행 → 종료 3."""
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker(down=True))
    assert main(["plan", "--no-github", "--project", str(project)]) == 0
    capsys.readouterr()
    code = main(["sync", "--project", str(project)])
    out = capsys.readouterr().out
    assert code == 3
    assert "[실패]" in out
    assert _lines(out)[-1].startswith("다음:")


def test_status_without_github_shows_documents_and_issue_table(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-13, AC-05.4, WF-F05: 어댑터 없이(gh 호출 불가) 문서 줄·영역별 표·다음: 을 보인다."""

    def boom() -> FakeTracker:
        raise AssertionError("status 는 GitHub 를 부르지 않는다")

    monkeypatch.setattr(sf.cli, "make_issue_tracker", boom)
    assert main(["plan", "--no-github", "--project", str(project)]) == 0
    capsys.readouterr()
    code = main(["status", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    text = "\n".join(lines)
    assert code == 0
    assert lines[0].startswith(f"sf status · {PKG} · RUN-")
    assert any(line.startswith("문서") for line in lines)
    assert any(line.startswith("DB") for line in lines)
    assert any(line.startswith("BE") for line in lines)
    assert "대기" in text
    assert lines[-1].startswith("다음:")


def test_status_exits_0_even_when_nothing_planned(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-13, 7-cli-spec: status 는 항상 종료 0. 이슈가 없어도 다음: 으로 끝난다."""
    code = main(["status", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    assert code == 0
    assert lines[-1].startswith("다음:")


def test_status_json_envelope_is_sf_v1(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """T-13, NFR-15: status --json 도 sf.v1 봉투이고 종료 코드 0."""
    code = main(["status", "--json", "--project", str(project)])
    envelope = json.loads(capsys.readouterr().out)
    assert code == 0
    assert envelope["schema"] == "sf.v1"
    assert envelope["command"] == "status"
    assert envelope["exit_code"] == 0
