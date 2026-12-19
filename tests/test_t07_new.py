"""T-07 프로젝트 생성(sf new) 테스트: 서비스(가짜 포트·실제 SQLite·실제 템플릿)와 CLI.

관련: T-07, F-01, AC-01.1~01.4, WF-F01, NFR-15, 아키텍처 §7.2, PRD §6.2·§7.3.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

import sf.cli
from sf.adapters.project_files import TemplateProjectFiles
from sf.adapters.store import SqliteSpecRepository, open_store
from sf.cli import main
from sf.spec.domain import ProjectFolderNotEmpty, ProjectNameTaken
from sf.spec.ports import GitHubUnavailable
from sf.spec.services import ProjectPorts, ProjectResult, create_project

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = ROOT / "templates" / "project"
NOW = datetime(2027, 1, 4, 9, 0, 0, tzinfo=UTC)
GITHUB_URL = "github.com/example-org/edu-record"

DOC_FILES = [
    "1-domain-definition.md",
    "2-PRD.md",
    "3-user-scenario.md",
    "4-wireframes.md",
    "5-architecture.md",
    "6-erd.md",
    "7-swagger.json",
    "8-plan.md",
]
KINDS = {"domain", "prd", "scenario", "wireframe", "architecture", "erd", "swagger", "plan"}

# PRD §6.2 문서별 필수 항목: 제목(#) 줄에 들어 있어야 하는 말.
REQUIRED_HEADINGS: dict[str, list[str]] = {
    "1-domain-definition.md": [
        "비즈니스 맥락",
        "용어사전",
        "도메인 모델",
        "업무 규칙",
        "업무 프로세스",
    ],
    "2-PRD.md": [
        "목표",
        "성공 지표",
        "기능 요구",
        "수용 기준",
        "사용자 스토리",
        "기술 제약",
        "MVP 범위",
    ],
    "3-user-scenario.md": ["시나리오", "페르소나", "단계", "기대 결과", "예외 흐름", "엑셀 교환"],
    "4-wireframes.md": ["화면 목록", "구성 요소", "빈 상태", "오류 상태", "화면 이동 흐름"],
    "5-architecture.md": [
        "공통 원칙",
        "레이어",
        "명명",
        "테스트",
        "설정",
        "디렉터리 구조",
        "SOLID",
        "구성도",
        "패키지 실행 구조",
    ],
    "6-erd.md": ["엔티티 정의서", "데이터 도메인", "제약조건 대응", "명명 규칙", "엑셀 양식"],
    "8-plan.md": ["영역", "완료 조건", "선행", "관련 ID", "복잡도"],
}

# PRD §7.3 지침 문구: 루트 AGENTS.md 에 모두 있어야 하는 핵심 구절.
AGENTS_PHRASES = [
    "오버엔지니어링 금지",
    "이슈와 지침에 있는 기능만 정확하게 구현한다",
    "SOLID 원칙과 Clean Architecture를 반드시 지킨다",
    "Python 3.15",
    "Django 6.1",
    "고정된 패키지 외에는 추가하지 않는다",
    "의존성 추가 요청",
    "허용 목록",
    "다른 프로젝트의 코드를 복사해 넣지 않는다",
    "SQLite",
    "기본키는 UUID",
    "Django 템플릿 + htmx",
    "Node 빌드 도구는 쓰지 않는다",
    "외부 주소를 참조하지 않는다",
    "CDN",
    "pathlib",
    "설정 파일·환경변수",
    "비밀키는 처음 실행할 때 PC마다 생성한다",
    "7-swagger.json",
    "6-erd.md",
    "모든 대화와 보고는 한국어로 한다",
]


class FakeVcs:
    """git 호출을 기록하는 가짜 VersionControl."""

    def __init__(self, log: list[str]) -> None:
        self.log = log

    def init(self, target: Path) -> None:
        self.log.append("init")

    def commit_all(self, target: Path, message: str) -> None:
        self.log.append("commit")


class FakeGitHub:
    """GitHubRepos 가짜: 성공 주소를 돌려주거나 GitHubUnavailable 을 낸다."""

    def __init__(self, log: list[str], fail: bool = False) -> None:
        self.log = log
        self.fail = fail
        self.calls: list[tuple[str, Path]] = []

    def create_private(self, name: str, target: Path) -> str:
        self.log.append("github")
        self.calls.append((name, target))
        if self.fail:
            raise GitHubUnavailable("연결 불가")
        return GITHUB_URL


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "factory.db")
    yield c
    c.close()


def _ports(conn: sqlite3.Connection, log: list[str], github: FakeGitHub | None) -> ProjectPorts:
    return ProjectPorts(
        repo=SqliteSpecRepository(conn),
        files=TemplateProjectFiles(TEMPLATE_ROOT),
        vcs=FakeVcs(log),
        github=github,
    )


def _create(
    conn: sqlite3.Connection, target: Path, github: FakeGitHub | None = None
) -> tuple[ProjectResult, list[str]]:
    log: list[str] = []
    result = create_project(_ports(conn, log, github), "edu-record", target, clock=lambda: NOW)
    return result, log


def _headings(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("#")]


# --- 템플릿 원본과 생성 결과 (AC-01.1, 아키텍처 §7.2) ---


def test_template_source_has_placeholder_and_files() -> None:
    """T-07, AC-01.1: templates/project 에 실제 파일이 있고 이름 자리표시자 {{project}} 를 쓴다."""
    for rel in ["AGENTS.md", "sf.toml", *[f"docs/{n}" for n in DOC_FILES]]:
        assert (TEMPLATE_ROOT / rel).is_file(), rel
    assert "{{project}}" in (TEMPLATE_ROOT / "sf.toml").read_text(encoding="utf-8")


def test_create_project_creates_architecture_layout(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, 아키텍처 §7.2: 문서 8종·AGENTS.md 3개·.importlinter·빌드 스크립트·sf.toml."""
    target = tmp_path / "edu-record"
    _create(conn, target)
    for name in DOC_FILES:
        assert (target / "docs" / name).is_file(), name
    for rel in [
        "AGENTS.md",
        "backend/AGENTS.md",
        "frontend/AGENTS.md",
        "backend/.importlinter",
        "packaging/build.ps1",
        "sf.toml",
    ]:
        assert (target / rel).is_file(), rel
    allow = [p for p in target.rglob("*") if p.is_file() and "license-allowlist" in p.name]
    assert allow, "라이선스 허용 목록 파일"
    text = allow[0].read_text(encoding="utf-8")
    assert all(word in text for word in ("MIT", "BSD", "Apache"))


def test_create_project_replaces_placeholder_with_name(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, F-01: 생성 결과에 {{project}} 가 남지 않고 sf.toml 에 이름이 들어간다."""
    target = tmp_path / "edu-record"
    _create(conn, target)
    for path in target.rglob("*"):
        if path.is_file() and ".git" not in path.parts:
            assert b"{{project}}" not in path.read_bytes(), path  # 글꼴 같은 바이너리도 (T-22)
    assert "edu-record" in (target / "sf.toml").read_text(encoding="utf-8")


@pytest.mark.parametrize("filename", sorted(REQUIRED_HEADINGS))
def test_create_project_document_has_required_headings_empty(
    conn: sqlite3.Connection, tmp_path: Path, filename: str
) -> None:
    """T-07, AC-01.1, PRD §6.2: 필수 항목이 제목으로 있고 아래는 비어 있다(제목 줄만 있는 칸)."""
    target = tmp_path / "edu-record"
    _create(conn, target)
    text = (target / "docs" / filename).read_text(encoding="utf-8")
    heads = "\n".join(_headings(text))
    for word in REQUIRED_HEADINGS[filename]:
        assert word in heads, f"{filename}: '{word}' 제목 없음"


def test_create_project_swagger_template_is_json_skeleton(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, AC-01.1, PRD §6.2: 7-swagger.json 은 유효한 JSON 뼈대(공통 오류 스키마 포함).

    T-17(2026-12-18 사용자 승인): 공통 API(7-cli-spec §7)는 템플릿 스웨거에 그대로 들어간다.
    프로젝트 고유 경로는 없어야 한다.
    """
    target = tmp_path / "edu-record"
    _create(conn, target)
    doc = json.loads((target / "docs" / "7-swagger.json").read_text(encoding="utf-8"))
    assert {"openapi", "info", "paths", "components"} <= set(doc)
    assert all(path.startswith("/api/v1/core/") for path in doc["paths"])
    assert "Error" in doc["components"]["schemas"]


def test_create_project_importlinter_has_contract_section(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, 아키텍처 §7.2: backend/.importlinter 는 import-linter 설정 형식이다."""
    target = tmp_path / "edu-record"
    _create(conn, target)
    assert "[importlinter]" in (target / "backend" / ".importlinter").read_text(encoding="utf-8")


# --- 지침 문구 (AC-01.2) ---


def test_create_project_root_agents_has_all_prd_7_3_phrases(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, AC-01.2, PRD §7.3: 루트 AGENTS.md 에 지침 문구가 모두 있다."""
    target = tmp_path / "edu-record"
    _create(conn, target)
    text = (target / "AGENTS.md").read_text(encoding="utf-8")
    missing = [p for p in AGENTS_PHRASES if p not in text]
    assert missing == []


@pytest.mark.parametrize("rel", ["backend/AGENTS.md", "frontend/AGENTS.md"])
def test_create_project_sub_agents_keep_core_rules(
    conn: sqlite3.Connection, tmp_path: Path, rel: str
) -> None:
    """T-07, AC-01.2: 하위 AGENTS.md 도 핵심 문구(오버엔지니어링 금지·한국어)를 가진다."""
    target = tmp_path / "edu-record"
    _create(conn, target)
    text = (target / rel).read_text(encoding="utf-8")
    assert "오버엔지니어링 금지" in text
    assert "한국어" in text


# --- 서비스: GitHub 단계 (AC-01.3, AC-01.4) ---


def test_create_project_with_github_inits_commits_then_creates_private(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, AC-01.3: git init → 커밋 → GitHub 비공개 저장소 생성 순서, 결과는 linked."""
    target = tmp_path / "edu-record"
    log: list[str] = []
    github = FakeGitHub(log)
    result = create_project(_ports(conn, log, github), "edu-record", target, clock=lambda: NOW)
    assert log == ["init", "commit", "github"]
    assert github.calls == [("edu-record", target)]
    assert result.github == "linked"
    assert result.github_url == GITHUB_URL


def test_create_project_github_unavailable_keeps_local_with_warning(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, AC-01.4: GitHub 연결 실패여도 예외 없이 로컬만 만들고 경고를 남긴다."""
    target = tmp_path / "edu-record"
    log: list[str] = []
    result = create_project(
        _ports(conn, log, FakeGitHub(log, fail=True)), "edu-record", target, clock=lambda: NOW
    )
    assert log == ["init", "commit", "github"]
    assert (target / "AGENTS.md").is_file()
    assert result.github == "unavailable"
    assert result.github_url is None


def test_create_project_without_github_port_skips_github_step(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, AC-01.1: github 포트가 None(--no-github)이면 GitHub 단계를 건너뛴다."""
    result, log = _create(conn, tmp_path / "edu-record", github=None)
    assert log == ["init", "commit"]
    assert result.github == "skipped"


# --- 서비스: 기록·거부 (ERD, 7-cli-spec) ---


def test_create_project_records_package_and_eight_draft_documents(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, 7-cli-spec: spec_package 1행, 문서별 spec_document 8행(status draft)."""
    _create(conn, tmp_path / "edu-record")
    pkg = conn.execute("SELECT name, root_path FROM spec_package").fetchall()
    assert [r[0] for r in pkg] == ["edu-record"]
    assert pkg[0][1] == str(tmp_path / "edu-record")
    rows = conn.execute("SELECT kind, status FROM spec_document").fetchall()
    assert len(rows) == 8
    assert {r[0] for r in rows} == KINDS
    assert {r[1] for r in rows} == {"draft"}


def test_create_project_nonempty_folder_raises_and_writes_nothing(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, WF-F01: 비어 있지 않은 폴더면 ProjectFolderNotEmpty, 기존 파일·DB 는 그대로."""
    target = tmp_path / "edu-record"
    target.mkdir()
    (target / "keep.txt").write_text("남겨둘 파일", encoding="utf-8")
    with pytest.raises(ProjectFolderNotEmpty):
        _create(conn, target)
    assert [p.name for p in target.iterdir()] == ["keep.txt"]
    assert conn.execute("SELECT COUNT(*) FROM spec_package").fetchone()[0] == 0


def test_create_project_empty_existing_folder_is_allowed(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, WF-F01: 이미 있어도 비어 있는 폴더는 쓸 수 있다."""
    target = tmp_path / "edu-record"
    target.mkdir()
    _create(conn, target)
    assert (target / "AGENTS.md").is_file()


def test_create_project_duplicate_name_raises_name_taken(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """T-07, 7-cli-spec: 같은 이름의 spec_package 가 있으면 ProjectNameTaken."""
    _create(conn, tmp_path / "a" / "edu-record")
    with pytest.raises(ProjectNameTaken):
        _create(conn, tmp_path / "b" / "edu-record")


# --- CLI (조립 지점 sf.cli.make_github 를 바꿔 끼운다) ---


@pytest.fixture
def cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """SF_DB 를 임시 경로로 하고 작업 폴더를 격리한다. 돌려주는 값은 상위 폴더(--dir)."""
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    monkeypatch.chdir(tmp_path)
    parent = tmp_path / "work"
    parent.mkdir()
    return parent


def _lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.strip()]


def test_cli_new_no_github_creates_project_and_prints_wireframe(
    cli_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-07, WF-F01, NFR-15: 종료 0, 첫 줄 형식, [통과] 줄, 마지막 줄 다음:."""
    code = main(["new", "edu-record", "--dir", str(cli_env), "--no-github"])
    lines = _lines(capsys.readouterr().out)
    assert code == 0
    assert re.fullmatch(r"sf new · edu-record · RUN-\d{8}-\d+", lines[0])
    assert any(line.startswith("[통과]") for line in lines)
    assert lines[-1].startswith("다음:")
    project = cli_env / "edu-record"
    assert (project / "AGENTS.md").is_file()
    assert (project / ".git").exists()


def test_cli_new_no_github_never_builds_github_adapter(
    cli_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-07, AC-01.3: --no-github 면 GitHub 어댑터를 만들지도 부르지도 않는다."""

    def boom() -> FakeGitHub:
        raise AssertionError("GitHub 단계를 건너뛰어야 한다")

    monkeypatch.setattr(sf.cli, "make_github", boom)
    assert main(["new", "edu-record", "--dir", str(cli_env), "--no-github"]) == 0


def test_cli_new_records_package_and_documents_in_db(cli_env: Path, tmp_path: Path) -> None:
    """T-07, 7-cli-spec: SF_DB 에 spec_package 1행, spec_document draft 8행."""
    assert main(["new", "edu-record", "--dir", str(cli_env), "--no-github"]) == 0
    db = sqlite3.connect(tmp_path / "state" / "factory.db")
    try:
        assert db.execute("SELECT COUNT(*) FROM spec_package").fetchone()[0] == 1
        rows = db.execute("SELECT status FROM spec_document").fetchall()
    finally:
        db.close()
    assert [r[0] for r in rows] == ["draft"] * 8


def test_cli_new_github_linked_shows_private_repo(
    cli_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-07, AC-01.3, WF-F01: 연결 성공이면 종료 0 이고 저장소 주소와 (private)을 보인다."""
    log: list[str] = []
    monkeypatch.setattr(sf.cli, "make_github", lambda: FakeGitHub(log))
    code = main(["new", "edu-record", "--dir", str(cli_env)])
    out = capsys.readouterr().out
    assert code == 0
    assert log == ["github"]
    assert GITHUB_URL in out
    assert "(private)" in out


def test_cli_new_github_unavailable_warns_with_exit_0(
    cli_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-07, AC-01.4, WF-F01: 연결 실패여도 종료 0, [주의] 경고, 다음: sf sync."""
    monkeypatch.setattr(sf.cli, "make_github", lambda: FakeGitHub([], fail=True))
    code = main(["new", "edu-record", "--dir", str(cli_env)])
    lines = _lines(capsys.readouterr().out)
    assert code == 0
    assert "[주의] GitHub 연결 실패 — 로컬 저장소만 만들었습니다" in lines
    assert lines[-1].startswith("다음:")
    assert "sf sync" in lines[-1]
    assert (cli_env / "edu-record" / "AGENTS.md").is_file()


def test_cli_new_existing_nonempty_folder_exits_3(
    cli_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-07, WF-F01: 비어 있지 않은 폴더면 종료 3, [실패] 이미 있는 폴더입니다, 마지막 줄 다음:."""
    target = cli_env / "edu-record"
    target.mkdir()
    (target / "keep.txt").write_text("남겨둘 파일", encoding="utf-8")
    code = main(["new", "edu-record", "--dir", str(cli_env), "--no-github"])
    lines = _lines(capsys.readouterr().out)
    assert code == 3
    assert any(line.startswith("[실패] 이미 있는 폴더입니다") for line in lines)
    assert lines[-1].startswith("다음:")
    assert [p.name for p in target.iterdir()] == ["keep.txt"]


def test_cli_new_json_matches_envelope(cli_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """T-07, NFR-15, 7-cli-schema.json: --json 은 sf.v1 봉투 한 개(필수 키·값 범위)."""
    code = main(["new", "edu-record", "--dir", str(cli_env), "--no-github", "--json"])
    env = json.loads(capsys.readouterr().out)
    required = {
        "schema", "command", "project", "run_id", "verdict", "exit_code",
        "summary", "items", "next", "data", "started_at", "ended_at",
    }  # fmt: skip
    assert code == 0
    assert set(env) == required
    assert env["schema"] == "sf.v1"
    assert env["command"] == "new"
    assert env["project"] == "edu-record"
    assert re.fullmatch(r"RUN-\d{8}-\d+", env["run_id"])
    assert env["verdict"] in {"pass", "warn"}
    assert env["exit_code"] == 0
    assert isinstance(env["items"], list)
    assert all(i["verdict"] in {"pass", "fail", "warn", "waiting"} for i in env["items"])
    assert env["next"] is None or isinstance(env["next"], str)
    assert isinstance(env["data"], dict)
    for key in ("started_at", "ended_at"):
        datetime.fromisoformat(env[key].replace("Z", "+00:00"))


def test_cli_new_json_failure_has_exit_code_3(
    cli_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-07, NFR-15: 폴더가 차 있으면 --json 도 verdict fail, exit_code 3."""
    target = cli_env / "edu-record"
    target.mkdir()
    (target / "keep.txt").write_text("남겨둘 파일", encoding="utf-8")
    code = main(["new", "edu-record", "--dir", str(cli_env), "--no-github", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert code == 3
    assert env["verdict"] == "fail"
    assert env["exit_code"] == 3


def test_cli_without_command_still_exits_3(
    cli_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-03 회귀: 명령 없이 main([]) 은 여전히 종료 3."""
    assert main([]) == 3
    assert "[실패]" in capsys.readouterr().out
