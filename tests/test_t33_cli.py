"""T-33 sf impact·sf plan --from-impact 명령 테스트 (가짜 IssueTracker, 실제 gh 호출 없음).

관련: T-33, F-18, AC-18.1, AC-18.2, AC-18.3, WF-F10, SC-07, BR-05, NFR-15, 7-cli-spec §1·§6.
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
from sf.production.ports import TrackerUnavailable

PKG = "edu-record"
TS = "2027-02-01T09:00:00Z"
PLAN = """\
# 지어낸 실행계획

- [ ] T-05 목록 API
  관련: FR-01 · 의존: 없음 · 영역: be · 복잡도: 중
  - [ ] 응답한다
- [ ] T-06 목록 화면
  관련: WF-01 · 의존: T-05 · 영역: fe · 복잡도: 중
  - [ ] 보인다
- [ ] T-07 다른 기능
  관련: FR-02 · 의존: 없음 · 영역: be · 복잡도: 하
  - [ ] 된다
"""
KEYS = ["FR-01", "FR-02", "US-01", "WF-01", "T-05", "T-06", "T-07"]
LINKS = [
    ("US-01", "FR-01"),
    ("T-05", "FR-01"),
    ("WF-01", "US-01"),
    ("T-06", "WF-01"),
    ("T-07", "FR-02"),
]
REFS = [
    ("T-05", "implements", "sf/lists/api.py:10"),
    ("T-06", "tests", "tests/test_screen.py:3"),
    ("T-07", "implements", "sf/other/unrelated.py:9"),
]


class FakeTracker:
    """메모리 IssueTracker."""

    def __init__(self, down: bool = False) -> None:
        self.numbers: list[int] = []
        self.down = down

    def create_issue(self, title: str, body: str, labels: list[str]) -> int:
        if self.down:
            raise TrackerUnavailable("연결 불가")
        number = 300 + len(self.numbers)
        self.numbers.append(number)
        return number

    def issue_state(self, number: int) -> str:
        return "open"

    def close_issue(self, number: int) -> None:
        return None


def _db(tmp_path: Path) -> sqlite3.Connection:
    return open_store(tmp_path / "state" / "factory.db")


def _seed(c: sqlite3.Connection, root: Path) -> None:
    c.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES (?,?,?,?)",
        ("pkg-1", TS, PKG, str(root)),
    )
    c.execute(
        "INSERT INTO spec_document (id, created_at, package_id, kind, version, path,"
        " content_hash, status) VALUES (?,?,?,?,?,?,?,?)",
        ("doc-1", TS, "pkg-1", "plan", "v1", "docs/8-plan.md", "h", "approved"),
    )
    c.execute(
        "INSERT INTO spec_check (id, created_at, package_id, package_hash, verdict,"
        " violation_count, report_path) VALUES (?,?,?,?,?,?,?)",
        ("chk-1", TS, "pkg-1", "h", "pass", 0, "r.json"),
    )
    for key in KEYS:
        c.execute(
            "INSERT INTO spec_item (id, created_at, package_id, document_id, item_key, kind,"
            " title, content_hash, line) VALUES (?,?,?,?,?,?,?,?,?)",
            (f"it-{key}", TS, "pkg-1", "doc-1", key, key.rsplit("-", 1)[0], f"{key} 제목", "h", 1),
        )
    for n, (src, dst) in enumerate(LINKS):
        c.execute(
            "INSERT INTO trace_link (id, created_at, from_item_id, to_item_id, link_kind, source)"
            " VALUES (?,?,?,?,?,?)",
            (f"ln-{n}", TS, f"it-{src}", f"it-{dst}", "derives", "document"),
        )
    for n, (src, kind, ref) in enumerate(REFS):
        c.execute(
            "INSERT INTO trace_link (id, created_at, from_item_id, to_ref, link_kind, source)"
            " VALUES (?,?,?,?,?,?)",
            (f"rf-{n}", TS, f"it-{src}", ref, kind, "code_comment"),
        )
    for key in ("T-05", "T-06", "T-07"):
        c.execute(
            "INSERT INTO issue (id, created_at, package_id, task_key, github_number, title,"
            " area, state) VALUES (?,?,?,?,?,?,?,?)",
            (f"is-{key}", TS, "pkg-1", key, int(key[2:]) + 10, f"{key} 제목", "be", "done"),
        )


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """sf.toml·8-plan.md·명세 항목·추적 링크·이슈 행이 있는 프로젝트."""
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    root = tmp_path / "work" / PKG
    (root / "docs").mkdir(parents=True)
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    (root / "docs" / "8-plan.md").write_text(PLAN, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    conn = _db(tmp_path)
    _seed(conn, root)
    conn.close()
    return root


def _lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.strip()]


def _issue_rows(tmp_path: Path) -> list[tuple[object, ...]]:
    conn = _db(tmp_path)
    rows = conn.execute("SELECT * FROM issue ORDER BY task_key").fetchall()
    conn.close()
    return [tuple(r) for r in rows]


def test_impact_prints_wf_f10_layout(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """T-33, AC-18.1, WF-F10, NFR-15: 공통 첫 줄, 제목 줄, 명세·코드·테스트 줄, 후보 수, 다음:."""
    code = main(["impact", "FR-01", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    assert code == 0
    assert lines[0].startswith(f"sf impact · {PKG} · RUN-")
    assert lines[1] == "FR-01 FR-01 제목 — 영향 범위 (추적 링크 기준)"
    spec = next(line for line in lines if line.startswith("명세"))
    for key in ("US-01", "WF-01", "T-05", "T-06"):
        assert key in spec
    assert "T-07" not in spec
    assert "sf/lists/api.py:10" in next(line for line in lines if line.startswith("코드"))
    assert "tests/test_screen.py:3" in next(line for line in lines if line.startswith("테스트"))
    assert any("다시 할 작업 후보 2개" in line for line in lines)
    assert lines[-1].startswith("다음:")
    assert lines[-1].endswith("sf plan --from-impact FR-01")


def test_impact_without_code_or_tests_prints_none(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-33, WF-F10: 코드·테스트가 없으면 '없음'. 후보 0이면 다음: 없음."""
    code = main(["impact", "US-01", "--project", str(project), "--depth", "1"])
    lines = _lines(capsys.readouterr().out)
    assert code == 0
    assert next(line for line in lines if line.startswith("코드")).endswith("없음")
    assert any("다시 할 작업 후보 0개" in line for line in lines)
    assert lines[-1] == "다음: 없음"


def test_impact_depth_limits_listing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """T-33, AC-18.1: --depth 1 이면 직접 링크 항목만 보인다."""
    assert main(["impact", "FR-01", "--depth", "1", "--project", str(project)]) == 0
    spec = next(line for line in _lines(capsys.readouterr().out) if line.startswith("명세"))
    assert "US-01" in spec
    assert "T-05" in spec
    assert "WF-01" not in spec
    assert "T-06" not in spec


def test_impact_unknown_id_exits_3_with_fail(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-33, 7-cli-spec `sf impact`: 없는 ID 는 [실패], 종료 3."""
    code = main(["impact", "BR-99", "--project", str(project)])
    out = capsys.readouterr().out
    assert code == 3
    assert "[실패]" in out
    assert _lines(out)[-1].startswith("다음:")


def test_impact_json_envelope_is_sf_v1(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """T-33, NFR-15, 7-cli-schema.json: --json 은 sf.v1 봉투 한 개, 종료 0."""
    code = main(["impact", "FR-01", "--json", "--project", str(project)])
    envelope = json.loads(capsys.readouterr().out)
    assert code == 0
    assert envelope["schema"] == "sf.v1"
    assert envelope["command"] == "impact"
    assert envelope["project"] == PKG
    assert envelope["exit_code"] == 0


def test_impact_does_not_change_issues(project: Path, tmp_path: Path) -> None:
    """T-33, AC-18.2: 조회만으로는 issue 행이 하나도 바뀌지 않는다."""
    before = _issue_rows(tmp_path)
    assert main(["impact", "FR-01", "--project", str(project)]) == 0
    assert _issue_rows(tmp_path) == before


def test_plan_from_impact_reworks_candidates_only(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-33, AC-18.2, AC-18.3: 후보 T-05·T-06 만 새 번호·waiting, 영향 없는 T-07 은 그대로."""
    tracker = FakeTracker()
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: tracker)
    before = {r[3]: r for r in _issue_rows(tmp_path)}
    code = main(["plan", "--from-impact", "FR-01", "--project", str(project)])
    after = {r[3]: r for r in _issue_rows(tmp_path)}
    assert code == 0
    assert after["T-07"] == before["T-07"]
    assert (after["T-05"][4], after["T-05"][7]) == (300, "waiting")
    assert (after["T-06"][4], after["T-06"][7]) == (301, "waiting")
    assert len(tracker.numbers) == 2


def test_plan_from_impact_header_and_exit_code_like_plan(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-33, AC-18.3: 첫 줄 'sf plan · 프로젝트 · RUN-', [통과], 마지막 줄 다음:, 종료 0."""
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker())
    code = main(["plan", "--from-impact", "FR-01", "--project", str(project)])
    lines = _lines(capsys.readouterr().out)
    assert code == 0
    assert lines[0].startswith(f"sf plan · {PKG} · RUN-")
    assert any(line.startswith("[통과]") for line in lines)
    assert lines[-1].startswith("다음:")


def test_plan_from_impact_github_down_keeps_local_rows(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-33, AC-18.3: 연결이 끊기면 [주의], 종료 0, 후보 행 번호 NULL, 비대상 행 불변."""
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker(down=True))
    before = {r[3]: r for r in _issue_rows(tmp_path)}
    code = main(["plan", "--from-impact", "FR-01", "--project", str(project)])
    after = {r[3]: r for r in _issue_rows(tmp_path)}
    assert code == 0
    assert "[주의]" in capsys.readouterr().out
    assert after["T-05"][4] is None
    assert after["T-07"] == before["T-07"]


def test_plan_from_impact_unknown_id_exits_3_without_changes(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-33: 없는 ID 면 종료 3, [실패], 이슈 행 불변."""
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker())
    before = _issue_rows(tmp_path)
    code = main(["plan", "--from-impact", "BR-99", "--project", str(project)])
    assert code == 3
    assert "[실패]" in capsys.readouterr().out
    assert _issue_rows(tmp_path) == before


def test_plan_from_impact_check_failed_exits_3(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-33, BR-05: 최신 점검이 실패면 plan 과 같이 종료 3, 이슈 행 불변."""
    monkeypatch.setattr(sf.cli, "make_issue_tracker", lambda: FakeTracker())
    conn = _db(tmp_path)
    conn.execute("UPDATE spec_check SET verdict='fail', violation_count=1")
    conn.close()
    before = _issue_rows(tmp_path)
    assert main(["plan", "--from-impact", "FR-01", "--project", str(project)]) == 3
    assert _issue_rows(tmp_path) == before
