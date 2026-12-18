"""T-31 문서 초안 보조 (sf draft) 도메인·유스케이스·명령 테스트 (가짜 작성 모델, 실제 SQLite).

관련: T-31, F-02, AC-02.1~02.3, BR-03, SC-01.2, SC-01.E2, 7-cli-spec §3 `sf draft`.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

import sf.cli as cli
from sf.adapters.store import SqliteSpecRepository, open_store
from sf.cli.draft import author_config
from sf.cli.project import Project
from sf.spec.domain import SpecVersionConflict
from sf.spec.draft import (
    PRD_REQUIRED_INFO,
    DraftResponseInvalid,
    next_version,
    parse_draft,
    template_sections,
)
from sf.spec.ports import ReviewModelUnavailable
from sf.spec.services import (
    DraftNeedsApproval,
    DraftNotesMissing,
    DraftRequest,
    draft_document,
    ingest_package,
)
from tests.t09_docs import DOMAIN, PRD, SWAGGER, valid_docs

PKG = "demo"
NOW = datetime(2027, 4, 2, 9, 0, tzinfo=UTC)
AUTHOR = "qwen3.6-35b-a3b"
TEMPLATES = Path(__file__).parents[1] / "templates" / "project" / "docs"
NOTES = "도서관 장비 대여를 관리한다. 학생은 학번으로 구분한다."


def _template(name: str) -> str:
    return (TEMPLATES / name).read_text(encoding="utf-8").replace("{{project}}", PKG)


DOMAIN_DRAFT = (
    "# demo 도메인정의서\n\n| 항목 | 내용 |\n| --- | --- |\n"
    "| 문서 ID | 체인 1단계 `1-domain-definition.md` |\n| 버전·상태 | v9 · 초안 |\n\n"
    "## 1. 비즈니스 맥락 (목적·범위·경계·이해관계자)\n\n장비 대여 관리.\n\n"
    "## 2. 용어사전\n\n- 학번: 학생 구분 번호\n\n"
    "## 3. 도메인 모델 (엔티티·값 객체·애그리게이트)\n\n학생, 장비, 대여.\n\n"
    "## 4. 업무 규칙 BR-xx (불변 규칙·검증 규칙·제약)\n\n"
    "**BR-01** 학번은 중복될 수 없다\n- 제약조건: 학번 유일\n\n"
    "## 5. 업무 프로세스\n\n(확인 필요)\n\n"
    "## 변경 이력\n\n| 버전 | 날짜 | 내용 |\n| --- | --- | --- |\n"
)

PRD_DRAFT = (
    "# demo PRD\n\n| 항목 | 내용 |\n| --- | --- |\n| 버전·상태 | v0 · 초안 |\n\n"
    "## 1. 목표·성공 지표\n\n대여 기록을 종이 없이 남긴다.\n\n"
    "## 2. 기능 요구 FR-xx와 수용 기준\n\n**FR-01** 학생 등록\n관련: BR-01, US-01\n\n"
    '## 3. 사용자 스토리 US-xx ("역할로서 / 원한다 / 그래서", 체크리스트, 우선순위, '
    "스토리 포인트, 관련 FR)\n\n"
    "**US-01** 학생 등록 이야기\n- 문장: 담당자로서 등록하고 싶다\n- 체크리스트:\n"
    "  - [ ] 저장하면 목록에 나온다\n\n"
    "## 4. 기술 제약 (Python 3.15, Django 6.1, SQLite, PyInstaller, 엑셀 교환 양식)\n\n"
    "기술: Python 3.15, Django 6.1, SQLite 를 쓴다.\n\n"
    "## 5. MVP 범위와 제외 범위\n\n(확인 필요)\n\n"
    "## 변경 이력\n\n| 버전 | 날짜 | 내용 |\n| --- | --- | --- |\n"
)


def _answer(document: str, questions: list[str] | None = None) -> str:
    lines = "\n".join(questions or [])
    return f"생각을 마쳤다.\n=== 초안 ===\n{document}=== 질문 ===\n{lines}\n=== 끝 ===\n"


class FakeDraftModel:
    """정해진 답을 돌려주거나 서버 중단을 흉내 내는 작성 모델."""

    def __init__(self, answer: str, name: str = AUTHOR) -> None:
        self.name = name
        self._answer = answer
        self.prompts: list[str] = []
        self.down = False

    def ask(self, prompt: str, max_tokens: int) -> str:
        self.prompts.append(prompt)
        if self.down:
            raise ReviewModelUnavailable("모델 서버 연결 실패 127.0.0.1:8081")
        return self._answer


# ---------------------------------------------------------------- 도메인


@pytest.mark.parametrize(
    ("current", "expected"),
    [("v0", "v0.1"), ("v0.1", "v0.2"), ("v0.9", "v0.10"), ("v1", "v1.1"), ("v2.3", "v2.4")],
)
def test_next_version_raises_minor(current: str, expected: str) -> None:
    """BR-22: 초안은 새 버전으로 쓴다 (같은 버전에 다른 내용은 거부되므로)."""
    assert next_version(current) == expected


def test_next_version_rejects_unknown_format() -> None:
    with pytest.raises(ValueError, match="버전"):
        next_version("2027-초안")


def test_template_sections_are_level_two_headings_in_order() -> None:
    """AC-02.1: 템플릿 구조 = `## ` 절 제목 순서."""
    sections = template_sections(DOMAIN, _template(DOMAIN))
    assert sections[0] == "1. 비즈니스 맥락 (목적·범위·경계·이해관계자)"
    assert sections[-1] == "변경 이력"
    assert len(sections) == 6


def test_template_sections_of_swagger_are_top_level_keys() -> None:
    assert template_sections(SWAGGER, _template(SWAGGER))[:3] == ("openapi", "info", "paths")


def test_parse_draft_sets_factory_version_and_keeps_known_questions() -> None:
    """AC-02.1·02.2: 버전은 공장이 정하고, 질문은 PRD 필수 정보(교안 05) 기준만 남긴다."""
    answer = _answer(
        PRD_DRAFT,
        [
            "- [페르소나] 주 사용자는 조교인가, 학생인가?",
            "- [날씨] 비 오는 날은 어떻게 하나?",
            "- [기술 결정] 바코드 스캐너를 쓰는가?",
            "- [페르소나] 주 사용자는 조교인가, 학생인가?",
        ],
    )
    draft = parse_draft(answer, PRD, _template(PRD), "v0.1")
    assert "| 버전·상태 | v0.1 · 초안 |" in draft.text
    assert [(q.topic, q.question) for q in draft.questions] == [
        ("페르소나", "주 사용자는 조교인가, 학생인가?"),
        ("기술 결정", "바코드 스캐너를 쓰는가?"),
    ]
    assert PRD_REQUIRED_INFO == ("페르소나", "기능 상세", "기술 결정")


def test_parse_draft_questions_of_other_documents_follow_template_sections() -> None:
    """AC-02.2: PRD 외 문서는 템플릿 절 이름이 질문 주제다. 그 밖의 주제는 버린다."""
    answer = _answer(
        DOMAIN_DRAFT,
        ["- [5. 업무 프로세스] 반납이 늦으면 어떻게 하나?", "- [잡담] 점심은?"],
    )
    draft = parse_draft(answer, DOMAIN, _template(DOMAIN), "v0.1")
    assert [q.topic for q in draft.questions] == ["5. 업무 프로세스"]
    assert "| 버전·상태 | v0.1 · 초안 |" in draft.text
    assert draft.text.startswith("# demo 도메인정의서")


@pytest.mark.parametrize(
    "answer",
    [
        "초안을 쓸 수 없다",
        _answer(DOMAIN_DRAFT.replace("## 2. 용어사전\n", "## 2. 낱말\n")),
        _answer(DOMAIN_DRAFT.replace("| 버전·상태 | v9 · 초안 |\n", "")),
        _answer(
            DOMAIN_DRAFT.replace("## 2. 용어사전\n\n- 학번: 학생 구분 번호\n\n", "")
            + "## 2. 용어사전\n"
        ),
    ],
    ids=["no-markers", "missing-section", "no-version-row", "wrong-order"],
)
def test_parse_draft_rejects_answers_off_template(answer: str) -> None:
    """AC-02.1: 템플릿 절이 빠지거나 순서가 다르거나 머리 표 버전이 없으면 쓸 수 없는 답."""
    with pytest.raises(DraftResponseInvalid):
        parse_draft(answer, DOMAIN, _template(DOMAIN), "v0.1")


def test_parse_draft_swagger_needs_json_with_template_keys() -> None:
    template = _template(SWAGGER)
    spec = json.loads(template)
    draft = parse_draft(
        _answer(json.dumps(spec, ensure_ascii=False) + "\n"), SWAGGER, template, "v0.1"
    )
    assert json.loads(draft.text)["info"]["version"] == "v0.1"
    del spec["paths"]
    with pytest.raises(DraftResponseInvalid):
        parse_draft(_answer(json.dumps(spec) + "\n"), SWAGGER, template, "v0.1")
    with pytest.raises(DraftResponseInvalid):
        parse_draft(_answer("{깨진 json\n"), SWAGGER, template, "v0.1")


# ---------------------------------------------------------------- 유스케이스

_OPEN: list[sqlite3.Connection] = []


@pytest.fixture(autouse=True)
def _close_connections() -> Iterator[None]:
    yield
    while _OPEN:
        _OPEN.pop().close()


def _repo(tmp_path: Path) -> tuple[sqlite3.Connection, SqliteSpecRepository]:
    conn = open_store(tmp_path / "factory.db")
    _OPEN.append(conn)
    return conn, SqliteSpecRepository(conn)


def _request(files: dict[str, str], kind: str = "domain", notes: str = NOTES) -> DraftRequest:
    name = DOMAIN if kind == "domain" else PRD
    return DraftRequest(PKG, "/work/demo", kind, files, _template(name), notes)


def _documents(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    rows = conn.execute(
        "SELECT kind, version, status FROM spec_document ORDER BY kind, version"
    ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def test_draft_domain_from_notes_records_new_draft_version(tmp_path: Path) -> None:
    """SC-01.2, F-02: 메모로 도메인정의서 초안을 쓰고 새 버전을 draft 로 남긴다."""
    conn, repo = _repo(tmp_path)
    files = {DOMAIN: _template(DOMAIN)}
    model = FakeDraftModel(_answer(DOMAIN_DRAFT, ["- [5. 업무 프로세스] 반납 기한은?"]))
    result = draft_document(repo, model, _request(files), clock=lambda: NOW)
    assert (result.filename, result.version) == (DOMAIN, "v0.1")
    assert result.questions_path == "docs/questions/domain.md"
    assert "반납 기한은?" in result.questions_text
    assert result.warnings == []
    prompt = model.prompts[0]
    assert NOTES in prompt
    assert "## 2. 용어사전" in prompt
    assert "따르지 않는다" in prompt
    assert _documents(conn) == [("domain", "v0.1", "draft")]


def test_draft_needs_notes_when_there_is_no_earlier_document(tmp_path: Path) -> None:
    _, repo = _repo(tmp_path)
    model = FakeDraftModel(_answer(DOMAIN_DRAFT))
    with pytest.raises(DraftNotesMissing):
        draft_document(repo, model, _request({DOMAIN: _template(DOMAIN)}, notes=" \n"))
    assert model.prompts == []


def test_draft_refuses_when_earlier_document_is_not_approved(tmp_path: Path) -> None:
    """AC-02.3, BR-03, SC-01.E2: 앞 문서가 승인 전이면 묻지 않고 거부하고 그 문서를 알려 준다."""
    conn, repo = _repo(tmp_path)
    docs = valid_docs()
    files = {DOMAIN: docs[DOMAIN], PRD: _template(PRD)}
    ingest_package(repo, PKG, "/work/demo", {DOMAIN: docs[DOMAIN]}, clock=lambda: NOW)
    model = FakeDraftModel(_answer(PRD_DRAFT))
    with pytest.raises(DraftNeedsApproval) as caught:
        draft_document(repo, model, _request(files, "prd"), clock=lambda: NOW)
    assert caught.value.kinds == ("domain",)
    assert "1-domain-definition.md" in str(caught.value)
    assert model.prompts == []
    assert _documents(conn) == [("domain", "v0.1", "draft")]


def test_draft_refuses_when_earlier_document_changed_after_approval(tmp_path: Path) -> None:
    """BR-03·BR-04: 승인 뒤 새 버전으로 바뀐 앞 문서는 승인 전으로 본다."""
    conn, repo = _repo(tmp_path)
    docs = valid_docs()
    ingest_package(repo, PKG, "/work/demo", {DOMAIN: docs[DOMAIN]}, clock=lambda: NOW)
    conn.execute("UPDATE spec_document SET status = 'approved' WHERE kind = 'domain'")
    changed = docs[DOMAIN].replace("| 버전 | v0.1 |", "| 버전 | v0.2 |")
    model = FakeDraftModel(_answer(PRD_DRAFT))
    with pytest.raises(DraftNeedsApproval):
        draft_document(repo, model, _request({DOMAIN: changed}, "prd"), clock=lambda: NOW)
    assert model.prompts == []


def test_draft_prd_uses_approved_domain_and_keeps_only_missing_info_questions(
    tmp_path: Path,
) -> None:
    """F-02, AC-02.1·02.2: 승인된 앞 문서를 넣어 쓰고, ID 규칙을 지킨 초안은 주의가 없다."""
    conn, repo = _repo(tmp_path)
    docs = valid_docs()
    ingest_package(repo, PKG, "/work/demo", {DOMAIN: docs[DOMAIN]}, clock=lambda: NOW)
    conn.execute("UPDATE spec_document SET status = 'approved' WHERE kind = 'domain'")
    files = {DOMAIN: docs[DOMAIN], PRD: _template(PRD)}
    model = FakeDraftModel(_answer(PRD_DRAFT, ["- [기능 상세] 반납 연장은 몇 번까지인가?"]))
    result = draft_document(repo, model, _request(files, "prd", notes=""), clock=lambda: NOW)
    assert "학번은 중복될 수 없다" in model.prompts[0]
    assert all(topic in model.prompts[0] for topic in PRD_REQUIRED_INFO)
    assert result.warnings == []
    assert [q.topic for q in result.questions] == ["기능 상세"]
    assert ("prd", "v0.1", "draft") in _documents(conn)


def test_draft_id_rule_violations_become_warnings(tmp_path: Path) -> None:
    """AC-02.1: 초안이 없는 ID 를 인용하면 점검 위반을 주의로 돌려준다."""
    conn, repo = _repo(tmp_path)
    docs = valid_docs()
    ingest_package(repo, PKG, "/work/demo", {DOMAIN: docs[DOMAIN]}, clock=lambda: NOW)
    conn.execute("UPDATE spec_document SET status = 'approved' WHERE kind = 'domain'")
    files = {DOMAIN: docs[DOMAIN], PRD: _template(PRD)}
    broken = PRD_DRAFT.replace("관련: BR-01, US-01", "관련: BR-77, US-01")
    result = draft_document(
        repo, FakeDraftModel(_answer(broken)), _request(files, "prd"), clock=lambda: NOW
    )
    assert [(v.rule, v.ref) for v in result.warnings] == [("R-01", "BR-77")]


def test_draft_server_down_or_invalid_answer_records_nothing(tmp_path: Path) -> None:
    conn, repo = _repo(tmp_path)
    files = {DOMAIN: _template(DOMAIN)}
    down = FakeDraftModel(_answer(DOMAIN_DRAFT))
    down.down = True
    with pytest.raises(ReviewModelUnavailable):
        draft_document(repo, down, _request(files), clock=lambda: NOW)
    with pytest.raises(DraftResponseInvalid):
        draft_document(repo, FakeDraftModel("모르겠다"), _request(files), clock=lambda: NOW)
    assert _documents(conn) == []


def test_draft_same_version_already_recorded_with_other_content_conflicts(tmp_path: Path) -> None:
    """BR-22: 이미 남은 v0.1 과 내용이 다른 v0.1 초안은 거부한다."""
    _, repo = _repo(tmp_path)
    files = {DOMAIN: _template(DOMAIN)}
    draft_document(repo, FakeDraftModel(_answer(DOMAIN_DRAFT)), _request(files), clock=lambda: NOW)
    other = DOMAIN_DRAFT.replace("장비 대여 관리.", "장비 대여 관리 시스템.")
    with pytest.raises(SpecVersionConflict):
        draft_document(repo, FakeDraftModel(_answer(other)), _request(files), clock=lambda: NOW)


# ---------------------------------------------------------------- 명령


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    root = tmp_path / "work" / PKG
    (root / "docs").mkdir(parents=True)
    (root / "sf.toml").write_text(
        f'[project]\nname = "{PKG}"\n\n[models]\nauthor = "{AUTHOR}"\n', encoding="utf-8"
    )
    for name in (DOMAIN, PRD):
        (root / "docs" / name).write_text(_template(name), encoding="utf-8")
    monkeypatch.chdir(root)
    return root


def _use_model(monkeypatch: pytest.MonkeyPatch, model: FakeDraftModel) -> list[tuple[str, str]]:
    made: list[tuple[str, str]] = []

    def factory(config: cli.ReviewModelConfig) -> FakeDraftModel:
        made.append((config.name, config.url))
        return model

    monkeypatch.setattr(cli, "make_draft_model", factory)
    return made


def test_cli_draft_domain_writes_draft_and_questions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """SC-01.2, 7-cli-spec §3: notes/ 메모로 초안·질문 목록을 쓰고 종료 0. 다음은 평가."""
    root = _project(tmp_path, monkeypatch)
    (root / "notes").mkdir()
    (root / "notes" / "interview.md").write_text(NOTES, encoding="utf-8")
    model = FakeDraftModel(_answer(DOMAIN_DRAFT, ["- [5. 업무 프로세스] 반납 기한은?"]))
    made = _use_model(monkeypatch, model)
    assert cli.main(["draft", "domain"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0].startswith("sf draft · demo · RUN-")
    assert "[통과] 초안 작성: docs/1-domain-definition.md v0.1" in out
    assert "[대기] 질문 1. [5. 업무 프로세스] 반납 기한은?" in out
    assert lines[-1].startswith("다음: ") and "sf review domain" in lines[-1]
    assert made == [(AUTHOR, "http://127.0.0.1:8081")]
    assert NOTES in model.prompts[0]
    written = (root / "docs" / DOMAIN).read_text(encoding="utf-8")
    assert "| 버전·상태 | v0.1 · 초안 |" in written
    questions = (root / "docs" / "questions" / "domain.md").read_text(encoding="utf-8")
    assert "반납 기한은?" in questions


def test_cli_draft_notes_option_and_json_envelope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, monkeypatch)
    (root / "memo.txt").write_text("메모 파일 하나만 쓴다", encoding="utf-8")
    model = FakeDraftModel(_answer(DOMAIN_DRAFT))
    _use_model(monkeypatch, model)
    assert cli.main(["draft", "domain", "--notes", "memo.txt", "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["schema"] == "sf.v1"
    assert body["data"]["document"] == DOMAIN
    assert body["data"]["version"] == "v0.1"
    assert body["data"]["questions"] == []
    assert body["data"]["questions_path"] == "docs/questions/domain.md"
    assert "메모 파일 하나만 쓴다" in model.prompts[0]


def test_cli_draft_prd_before_domain_approval_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """SC-01.E2, AC-02.3: 먼저 승인할 문서 이름과 함께 거부, 종료 3, 파일은 그대로."""
    root = _project(tmp_path, monkeypatch)
    model = FakeDraftModel(_answer(PRD_DRAFT))
    _use_model(monkeypatch, model)
    assert cli.main(["draft", "prd"]) == 3
    out = capsys.readouterr().out
    assert "1-domain-definition.md" in out
    assert out.splitlines()[-1] == "다음: sf approve domain"
    assert model.prompts == []
    assert (root / "docs" / PRD).read_text(encoding="utf-8") == _template(PRD)


def test_cli_draft_without_notes_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch)
    _use_model(monkeypatch, FakeDraftModel(_answer(DOMAIN_DRAFT)))
    assert cli.main(["draft", "domain"]) == 3
    assert "notes/" in capsys.readouterr().out
    assert cli.main(["draft", "domain", "--notes", "없는파일.md"]) == 3


def test_cli_draft_server_down_exits_three_and_invalid_answer_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, monkeypatch)
    (root / "notes").mkdir()
    (root / "notes" / "a.md").write_text(NOTES, encoding="utf-8")
    down = FakeDraftModel(_answer(DOMAIN_DRAFT))
    down.down = True
    _use_model(monkeypatch, down)
    assert cli.main(["draft", "domain"]) == 3
    assert "8081" in capsys.readouterr().out
    _use_model(monkeypatch, FakeDraftModel("모르겠다"))
    assert cli.main(["draft", "domain"]) == 1
    assert (root / "docs" / DOMAIN).read_text(encoding="utf-8") == _template(DOMAIN)


def test_cli_draft_warnings_are_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, monkeypatch)
    (root / "notes").mkdir()
    (root / "notes" / "a.md").write_text(NOTES, encoding="utf-8")
    broken = DOMAIN_DRAFT.replace(
        "**BR-01** 학번은 중복될 수 없다\n- 제약조건: 학번 유일\n",
        "**BR-01** 학번은 중복될 수 없다\n",
    )
    _use_model(monkeypatch, FakeDraftModel(_answer(broken)))
    assert cli.main(["draft", "domain"]) == 0
    out = capsys.readouterr().out
    assert "[주의] docs/1-domain-definition.md:" in out
    assert "R-07" in out
    assert root.joinpath("docs", DOMAIN).is_file()


def test_drafted_document_cannot_be_approved_before_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-31 완료 조건 2: 초안은 sf review 를 거쳐야 승인 대상이 된다 (draft 상태, 승인 거부)."""
    root = _project(tmp_path, monkeypatch)
    (root / "notes").mkdir()
    (root / "notes" / "a.md").write_text(NOTES, encoding="utf-8")
    _use_model(monkeypatch, FakeDraftModel(_answer(DOMAIN_DRAFT)))
    assert cli.main(["draft", "domain"]) == 0
    capsys.readouterr()
    monkeypatch.setattr(cli, "ask_user", lambda prompt: "승인")
    assert cli.main(["approve", "domain"]) == 3
    assert "sf review" in capsys.readouterr().out
    conn = sqlite3.connect(tmp_path / "state" / "factory.db")
    try:
        status = conn.execute(
            "SELECT status FROM spec_document WHERE kind = 'domain' AND version = 'v0.1'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert status == "draft"


def test_author_config_defaults_env_and_template(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """설정: sf.toml [models] → SF_AUTHOR_URL. 기본은 docs/env.md 주 모델 포트 8081."""
    template = Path(__file__).parents[1] / "templates" / "project" / "sf.toml"
    (tmp_path / "sf.toml").write_text(
        template.read_text(encoding="utf-8").replace("{{project}}", PKG), encoding="utf-8"
    )
    project = Project(tmp_path, PKG)
    assert author_config(project) == cli.ReviewModelConfig(
        AUTHOR, "llama.cpp", "http://127.0.0.1:8081"
    )
    monkeypatch.setenv("SF_AUTHOR_URL", "http://localhost:9001")
    assert author_config(project).url == "http://localhost:9001"


def test_make_draft_model_builds_localhost_adapter() -> None:
    """조립: 작성 모델도 localhost 주소만 받는다 (NFR-03)."""
    model = cli.make_draft_model(cli.ReviewModelConfig(AUTHOR, "llama.cpp", "http://127.0.0.1:9"))
    assert model.name == AUTHOR
    with pytest.raises(ReviewModelUnavailable):
        model.ask("x", max_tokens=1)
    with pytest.raises(ValueError, match="localhost"):
        cli.make_draft_model(cli.ReviewModelConfig("m", "llama.cpp", "http://10.1.1.1:8081"))


def test_cli_draft_bad_author_url_or_version_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, monkeypatch)
    (root / "notes").mkdir()
    (root / "notes" / "a.md").write_text(NOTES, encoding="utf-8")
    monkeypatch.setenv("SF_AUTHOR_URL", "http://10.1.1.1:8081")
    assert cli.main(["draft", "domain"]) == 3
    assert "작성 모델 설정 오류" in capsys.readouterr().out
    monkeypatch.delenv("SF_AUTHOR_URL")
    _use_model(monkeypatch, FakeDraftModel(_answer(DOMAIN_DRAFT)))
    doc = root / "docs" / DOMAIN
    doc.write_text(doc.read_text(encoding="utf-8").replace("v0 · 초안", "초안본"), encoding="utf-8")
    assert cli.main(["draft", "domain"]) == 3
    assert "버전" in capsys.readouterr().out
