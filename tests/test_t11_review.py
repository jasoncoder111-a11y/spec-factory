"""T-11 문서 평가 (sf review) 도메인·유스케이스·명령 테스트 (가짜 평가 모델, 실제 SQLite).

관련: T-11, F-03, AC-03.1~03.3, BR-06, WF-F03, 7-cli-spec §3, ERD `review`.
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
from sf.cli.project import Project
from sf.cli.review import review_config
from sf.spec.domain import SpecVersionConflict, review_blockers
from sf.spec.ports import ReviewModelUnavailable
from sf.spec.review import (
    REVIEW_CRITERIA,
    ReviewResponseInvalid,
    SameModelFamily,
    ensure_different_family,
    model_family,
    parse_review,
    review_report,
    review_report_name,
)
from sf.spec.services import ReviewRequest, ingest_package, review_document
from tests.t09_docs import DOMAIN, PRD, SCENARIO, SWAGGER, replaced, valid_docs

PKG = "demo"
NOW = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
AUTHOR = "qwen3.6-35b-a3b"
REVIEWER = "gpt-oss-20b"

SCORES = {
    "completeness": 4,
    "clarity": 3,
    "traceability": 5,
    "verifiability": 3,
    "maintainability": 4,
}
FINDINGS = [
    {"criterion": "clarity", "location": "§1 BR-01", "problem": "학번 형식이 없음",
     "fix": "자릿수와 문자 규칙을 적을 것"},
    {"criterion": "clarity", "location": "§1", "problem": "용어가 섞임", "fix": "하나로 통일"},
    {"criterion": "verifiability", "location": "§1 BR-01", "problem": "검증 기준 없음",
     "fix": "중복 판정 기준을 적을 것"},
]  # fmt: skip


def _answer(
    scores: dict[str, int] | None = None, findings: list[dict[str, str]] | None = None
) -> str:
    body = {"scores": scores or SCORES, "findings": FINDINGS if findings is None else findings}
    return "생각을 마쳤다.\n```json\n" + json.dumps(body, ensure_ascii=False) + "\n```\n"


class FakeReviewModel:
    """정해진 답을 돌려주거나 서버 중단을 흉내 내는 평가 모델."""

    def __init__(self, answer: str | None = None, name: str = REVIEWER) -> None:
        self.name = name
        self._answer = _answer() if answer is None else answer
        self.prompts: list[str] = []
        self.down = False

    def ask(self, prompt: str, max_tokens: int) -> str:
        self.prompts.append(prompt)
        if self.down:
            raise ReviewModelUnavailable("모델 서버 연결 실패 127.0.0.1:8082")
        return self._answer


# ---------------------------------------------------------------- 도메인


@pytest.mark.parametrize(
    ("name", "family"),
    [
        ("gpt-oss-20b", "gpt"),
        ("qwen3.6-35b-a3b", "qwen"),
        ("Qwen3.6-35B-A3B-UD-IQ3_S.gguf", "qwen"),
        ("mlx-community/Qwen2.5-0.5B-Instruct-4bit", "qwen"),
        ("exaone3.5:2.4b", "exaone"),
    ],
)
def test_model_family_is_leading_letters_of_model_name(name: str, family: str) -> None:
    """BR-06: 계열은 모델 이름 앞의 영문자(조직 접두어 제외)."""
    assert model_family(name) == family


def test_same_family_reviewer_is_rejected() -> None:
    """BR-06, AC-03.1: 작성 모델과 같은 계열은 평가할 수 없다."""
    with pytest.raises(SameModelFamily, match="qwen"):
        ensure_different_family("qwen3.6-35b-a3b", "Qwen2.5-0.5B")
    ensure_different_family(AUTHOR, REVIEWER)


def test_parse_review_reads_json_block_in_answer() -> None:
    """F-03: 답 안의 JSON 에서 5개 기준 점수와 지적을 읽는다."""
    review = parse_review(_answer())
    assert review.scores == SCORES
    assert [f.criterion for f in review.findings] == ["clarity", "clarity", "verifiability"]
    assert review.findings[0].location == "§1 BR-01"
    assert review.findings[0].fix == "자릿수와 문자 규칙을 적을 것"


def test_parse_review_accepts_bare_json() -> None:
    """F-03: 코드 블록 없이 JSON 만 와도 읽는다."""
    review = parse_review(json.dumps({"scores": SCORES, "findings": []}))
    assert review.findings == ()


@pytest.mark.parametrize(
    "answer",
    [
        "점수를 매길 수 없다",
        "```json\n{\"scores\": \n```",
        json.dumps({"scores": {**SCORES, "clarity": 6}, "findings": []}),
        json.dumps({"scores": {**SCORES, "clarity": "3"}, "findings": []}),
        json.dumps({"scores": {k: v for k, v in SCORES.items() if k != "clarity"}, "findings": []}),
        json.dumps({"scores": SCORES, "findings": [{"criterion": "clarity", "problem": "x"}]}),
        json.dumps(
            {"scores": SCORES, "findings": [{"criterion": "speed", "location": "§1",
                                             "problem": "x", "fix": "y"}]}
        ),
        json.dumps({"scores": SCORES, "findings": "없음"}),
    ],
)  # fmt: skip
def test_parse_review_rejects_incomplete_answers(answer: str) -> None:
    """AC-03.2: 점수 5개(1~5)와 지적마다 위치·고칠 방향이 없으면 받지 않는다."""
    with pytest.raises(ReviewResponseInvalid):
        parse_review(answer)


def test_review_report_name_keeps_versions_apart() -> None:
    """AC-03.3, WF-F03: docs/reviews/<문서 이름>.<버전>.md."""
    assert review_report_name(DOMAIN, "v3") == "1-domain-definition.v3.md"
    assert review_report_name(SWAGGER, "1.2.0") == "7-swagger.1.2.0.md"


def test_review_report_lists_scores_and_findings_with_location_and_fix() -> None:
    """AC-03.2, WF-F03: 보고서에 평가 모델·작성 모델·기준별 점수·지적(위치·고칠 방향)."""
    text = review_report(DOMAIN, "v3", REVIEWER, AUTHOR, parse_review(_answer()))
    assert "gpt-oss-20b" in text
    assert "qwen3.6-35b-a3b" in text
    for label in REVIEW_CRITERIA.values():
        assert label in text
    assert "§1 BR-01" in text
    assert "자릿수와 문자 규칙을 적을 것" in text
    assert "| 명확성 | 3 | 2 |" in text


def test_review_blockers_skips_rules_that_need_later_documents() -> None:
    """F-03: PRD 를 평가할 때 아직 없는 시나리오(US→SC, R-03)는 막지 않는다."""
    docs = valid_docs()
    assert review_blockers({DOMAIN: docs[DOMAIN], PRD: docs[PRD]}, PRD) == []


def test_review_blockers_allow_citing_ids_of_later_documents() -> None:
    """F-03: 도메인정의서가 실행계획의 T 를 미리 인용해도(R-01, 뒤 문서) 평가를 막지 않는다."""
    docs = valid_docs()
    early = {DOMAIN: docs[DOMAIN] + "\n관련 작업: T-01\n"}
    assert review_blockers(early, DOMAIN) == []


def test_review_blockers_reports_broken_references_in_the_document() -> None:
    """F-03, 7-cli-spec §3: 이 문서의 끊긴 참조(R-01)는 평가를 막는다."""
    docs = replaced(valid_docs(), PRD, "관련: BR-01, US-01", "관련: BR-77, US-01")
    blockers = review_blockers(docs, PRD)
    assert [v.rule for v in blockers] == ["R-01"]
    assert blockers[0].file == PRD


def test_review_blockers_ignore_violations_in_other_documents() -> None:
    """F-03: 다른 문서의 위반은 이 문서의 평가를 막지 않는다."""
    docs = replaced(valid_docs(), PRD, "관련: BR-01, US-01", "관련: BR-77, US-01")
    assert review_blockers(docs, DOMAIN) == []


@pytest.mark.parametrize("name", list(valid_docs()))
def test_review_blockers_none_for_valid_package(name: str) -> None:
    """F-03: 위반 없는 패키지의 문서 8종은 모두 평가할 수 있다."""
    assert review_blockers(valid_docs(), name) == []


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


def _request(docs: dict[str, str], filename: str = DOMAIN) -> ReviewRequest:
    return ReviewRequest(PKG, "/work/demo", filename, docs, AUTHOR)


def _reviews(conn: sqlite3.Connection) -> list[tuple[str, str, int, int, str, str]]:
    rows = conn.execute(
        "SELECT d.version, r.criterion, r.score, r.finding_count, r.reviewer_model, r.report_path "
        "FROM review r JOIN spec_document d ON d.id = r.document_id ORDER BY d.version, r.criterion"
    ).fetchall()
    return [(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows]


def test_review_document_records_five_criteria_and_marks_reviewed(tmp_path: Path) -> None:
    """AC-03.1·03.3, ERD review: 기준 5개 행, 지적 수, 평가 모델, 보고서 위치. 문서는 reviewed."""
    conn, repo = _repo(tmp_path)
    docs = valid_docs()
    ingest_package(repo, PKG, "/work/demo", docs, clock=lambda: NOW)
    model = FakeReviewModel()
    result = review_document(repo, model, _request(docs), clock=lambda: NOW)
    assert result.blockers == []
    assert result.review is not None
    assert result.version == "v0.1"
    assert result.report_path == "docs/reviews/1-domain-definition.v0.1.md"
    assert "BR-01" in model.prompts[0]
    rows = _reviews(conn)
    assert [(r[1], r[2], r[3]) for r in rows] == [
        ("clarity", 3, 2),
        ("completeness", 4, 0),
        ("maintainability", 4, 0),
        ("traceability", 5, 0),
        ("verifiability", 3, 1),
    ]
    assert {r[4] for r in rows} == {REVIEWER}
    assert {r[5] for r in rows} == {"docs/reviews/1-domain-definition.v0.1.md"}
    status = conn.execute("SELECT status FROM spec_document WHERE kind = 'domain'").fetchone()[0]
    assert status == "reviewed"


def test_review_document_ingests_new_version_and_keeps_old_reviews(tmp_path: Path) -> None:
    """AC-03.3: 새 버전을 평가하면 버전별로 따로 남는다."""
    conn, repo = _repo(tmp_path)
    docs = valid_docs()
    ingest_package(repo, PKG, "/work/demo", docs, clock=lambda: NOW)
    review_document(repo, FakeReviewModel(), _request(docs), clock=lambda: NOW)
    newer = replaced(docs, DOMAIN, "| 버전 | v0.1 |", "| 버전 | v0.2 |")
    result = review_document(repo, FakeReviewModel(), _request(newer), clock=lambda: NOW)
    assert result.report_path == "docs/reviews/1-domain-definition.v0.2.md"
    versions = [r[0] for r in _reviews(conn)]
    assert versions.count("v0.1") == 5
    assert versions.count("v0.2") == 5


def test_review_document_with_blockers_does_not_ask_model(tmp_path: Path) -> None:
    """7-cli-spec §3: sf check 가 실패한 문서는 평가하지 않는다. 아무것도 쓰지 않는다."""
    conn, repo = _repo(tmp_path)
    docs = replaced(valid_docs(), PRD, "관련: BR-01, US-01", "관련: BR-77, US-01")
    model = FakeReviewModel()
    result = review_document(repo, model, _request(docs, PRD), clock=lambda: NOW)
    assert [v.rule for v in result.blockers] == ["R-01"]
    assert result.review is None
    assert model.prompts == []
    assert conn.execute("SELECT COUNT(*) FROM review").fetchone()[0] == 0


def test_review_document_rejects_same_family_before_asking(tmp_path: Path) -> None:
    """BR-06: 같은 계열 모델이면 묻지 않고 거부한다."""
    _, repo = _repo(tmp_path)
    model = FakeReviewModel(name="qwen2.5-14b")
    with pytest.raises(SameModelFamily):
        review_document(repo, model, _request(valid_docs()), clock=lambda: NOW)
    assert model.prompts == []


def test_review_document_server_down_writes_no_review(tmp_path: Path) -> None:
    """7-cli-spec §3: 모델 서버가 없으면 평가 기록을 남기지 않는다."""
    conn, repo = _repo(tmp_path)
    model = FakeReviewModel()
    model.down = True
    with pytest.raises(ReviewModelUnavailable):
        review_document(repo, model, _request(valid_docs()), clock=lambda: NOW)
    assert conn.execute("SELECT COUNT(*) FROM review").fetchone()[0] == 0


def test_review_document_invalid_answer_writes_no_review(tmp_path: Path) -> None:
    """AC-03.2: 쓸 수 없는 답이면 기록하지 않는다."""
    conn, repo = _repo(tmp_path)
    with pytest.raises(ReviewResponseInvalid):
        review_document(
            repo, FakeReviewModel("모르겠다"), _request(valid_docs()), clock=lambda: NOW
        )
    assert conn.execute("SELECT COUNT(*) FROM review").fetchone()[0] == 0


def test_review_document_same_version_changed_content_conflicts(tmp_path: Path) -> None:
    """BR-22: 같은 버전인데 내용이 다르면 버전을 올리라고 거부한다."""
    _, repo = _repo(tmp_path)
    docs = valid_docs()
    ingest_package(repo, PKG, "/work/demo", docs, clock=lambda: NOW)
    changed = replaced(docs, DOMAIN, "학번은 중복될 수 없다", "학번은 겹칠 수 없다")
    with pytest.raises(SpecVersionConflict):
        review_document(repo, FakeReviewModel(), _request(changed), clock=lambda: NOW)


def test_review_does_not_downgrade_approved_document(tmp_path: Path) -> None:
    """ERD §1.3: 이미 승인된 문서를 다시 평가해도 상태는 approved 그대로."""
    conn, repo = _repo(tmp_path)
    docs = valid_docs()
    ingest_package(repo, PKG, "/work/demo", docs, clock=lambda: NOW)
    conn.execute("UPDATE spec_document SET status = 'approved' WHERE kind = 'domain'")
    review_document(repo, FakeReviewModel(), _request(docs), clock=lambda: NOW)
    status = conn.execute("SELECT status FROM spec_document WHERE kind = 'domain'").fetchone()[0]
    assert status == "approved"


# ---------------------------------------------------------------- 명령


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, docs: dict[str, str]) -> Path:
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    root = tmp_path / "work" / PKG
    (root / "docs").mkdir(parents=True)
    (root / "sf.toml").write_text(
        f'[project]\nname = "{PKG}"\n\n[models]\nauthor = "{AUTHOR}"\nreview = "{REVIEWER}"\n',
        encoding="utf-8",
    )
    for name, text in docs.items():
        (root / "docs" / name).write_text(text, encoding="utf-8")
    monkeypatch.chdir(root)
    return root


def _use_model(monkeypatch: pytest.MonkeyPatch, model: FakeReviewModel) -> list[tuple[str, str]]:
    made: list[tuple[str, str]] = []

    def factory(config: cli.ReviewModelConfig) -> FakeReviewModel:
        made.append((config.name, config.url))
        model.name = config.name
        return model

    monkeypatch.setattr(cli, "make_review_model", factory)
    return made


def test_cli_review_prints_wf_f03_and_saves_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """WF-F03: 평가 모델·작성 모델, 기준별 점수, 지적, 저장 위치, 다음. 종료 0."""
    root = _project(tmp_path, monkeypatch, valid_docs())
    made = _use_model(monkeypatch, FakeReviewModel())
    assert cli.main(["review", "domain"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("sf review · demo · RUN-")
    assert "평가 모델 gpt-oss-20b (작성: qwen3.6-35b-a3b)" in out[1]
    assert "1-domain-definition.md v0.1" in out[1]
    text = "\n".join(out)
    assert "명확성" in text
    assert "← 지적 2건" in text
    assert " 1. §1 BR-01 학번 형식이 없음 → 자릿수와 문자 규칙을 적을 것" in text
    assert "저장: docs/reviews/1-domain-definition.v0.1.md" in text
    assert out[-1] == "다음: 고친 뒤 다시 sf review domain 또는 승인 sf approve domain"
    report = root / "docs" / "reviews" / "1-domain-definition.v0.1.md"
    assert "자릿수와 문자 규칙을 적을 것" in report.read_text(encoding="utf-8")
    assert made == [(REVIEWER, "http://127.0.0.1:8082")]


def test_cli_review_json_envelope_has_scores_and_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """NFR-15: --json 은 sf.v1 봉투, data 에 점수·지적·보고서 위치."""
    _project(tmp_path, monkeypatch, valid_docs())
    _use_model(monkeypatch, FakeReviewModel())
    assert cli.main(["review", "domain", "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["schema"] == "sf.v1"
    assert body["exit_code"] == 0
    data = body["data"]
    assert data["scores"] == SCORES
    assert data["reviewer_model"] == REVIEWER
    assert data["author_model"] == AUTHOR
    assert data["version"] == "v0.1"
    assert data["report_path"] == "docs/reviews/1-domain-definition.v0.1.md"
    assert data["findings"][0] == FINDINGS[0]


def test_cli_review_model_option_and_env_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """7-cli-spec §1.3·§3: --model 이 설정을 덮고, SF_REVIEW_URL 이 주소를 덮는다."""
    _project(tmp_path, monkeypatch, valid_docs())
    monkeypatch.setenv("SF_REVIEW_URL", "http://127.0.0.1:11434")
    made = _use_model(monkeypatch, FakeReviewModel())
    assert cli.main(["review", "domain", "--model", "exaone3.5:7.8b"]) == 0
    assert made == [("exaone3.5:7.8b", "http://127.0.0.1:11434")]
    assert "평가 모델 exaone3.5:7.8b" in capsys.readouterr().out


def test_cli_review_check_failure_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """7-cli-spec §3: check 실패 문서는 평가하지 않고 종료 1, 위반 위치를 보여 준다."""
    docs = replaced(valid_docs(), PRD, "관련: BR-01, US-01", "관련: BR-77, US-01")
    _project(tmp_path, monkeypatch, docs)
    model = FakeReviewModel()
    _use_model(monkeypatch, model)
    assert cli.main(["review", "prd"]) == 1
    out = capsys.readouterr().out
    assert "[실패]" in out
    assert "2-PRD.md:" in out
    assert "R-01" in out
    assert model.prompts == []
    assert out.splitlines()[-1] == "다음: 위반을 고친 뒤 다시 sf review prd"


def test_cli_review_server_down_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """7-cli-spec §3: 모델 서버 없음은 종료 3."""
    _project(tmp_path, monkeypatch, valid_docs())
    model = FakeReviewModel()
    model.down = True
    _use_model(monkeypatch, model)
    assert cli.main(["review", "domain"]) == 3
    out = capsys.readouterr().out
    assert "[실패] 평가 모델 서버에 연결할 수 없습니다" in out
    assert "127.0.0.1:8082" in out
    assert out.splitlines()[-1].startswith("다음: 리뷰 모델 서버를 띄운 뒤")


def test_cli_review_same_family_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BR-06: 작성 모델과 같은 계열을 고르면 종료 3."""
    _project(tmp_path, monkeypatch, valid_docs())
    _use_model(monkeypatch, FakeReviewModel())
    assert cli.main(["review", "domain", "--model", "qwen2.5-14b"]) == 3
    assert "BR-06" in capsys.readouterr().out


def test_cli_review_invalid_answer_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-03.2: 쓸 수 없는 답이면 종료 1, 보고서를 쓰지 않는다."""
    root = _project(tmp_path, monkeypatch, valid_docs())
    _use_model(monkeypatch, FakeReviewModel("모르겠다"))
    assert cli.main(["review", "domain"]) == 1
    assert "[실패] 평가 모델의 답을 읽을 수 없습니다" in capsys.readouterr().out
    assert not (root / "docs" / "reviews").exists()


def test_cli_review_missing_document_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """7-cli-spec §1: 문서 파일이 없으면 사용 오류(3)."""
    docs = valid_docs()
    del docs[SCENARIO]
    _project(tmp_path, monkeypatch, docs)
    _use_model(monkeypatch, FakeReviewModel())
    assert cli.main(["review", "scenario"]) == 3
    assert "3-user-scenario.md" in capsys.readouterr().out


def test_cli_review_version_conflict_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BR-22: 같은 버전인데 내용이 바뀌었으면 버전을 올리라고 종료 3."""
    root = _project(tmp_path, monkeypatch, valid_docs())
    _use_model(monkeypatch, FakeReviewModel())
    assert cli.main(["review", "domain"]) == 0
    doc = root / "docs" / DOMAIN
    doc.write_text(doc.read_text(encoding="utf-8").replace("중복될", "겹칠"), encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["review", "domain"]) == 3
    assert "버전" in capsys.readouterr().out


def test_cli_review_defaults_without_models_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """설정 기본값: 작성 qwen3.6-35b-a3b, 평가 gpt-oss-20b, 주소 127.0.0.1:8082 (docs/env.md)."""
    root = _project(tmp_path, monkeypatch, valid_docs())
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    made = _use_model(monkeypatch, FakeReviewModel())
    assert cli.main(["review", "domain"]) == 0
    assert made == [(REVIEWER, "http://127.0.0.1:8082")]


def test_make_review_model_builds_localhost_adapter() -> None:
    """조립: 실제 어댑터는 localhost 주소만 받는다 (NFR-03)."""
    model = cli.make_review_model(
        cli.ReviewModelConfig("gpt-oss-20b", "llama.cpp", "http://127.0.0.1:9")
    )
    assert model.name == "gpt-oss-20b"
    with pytest.raises(ReviewModelUnavailable):
        model.ask("x", max_tokens=1)
    with pytest.raises(ValueError, match="localhost"):
        cli.make_review_model(cli.ReviewModelConfig("m", "llama.cpp", "http://10.1.1.1:8082"))


def test_template_sf_toml_models_match_defaults(tmp_path: Path) -> None:
    """T-11: sf new 가 만드는 sf.toml 의 [models] 가 기본값과 같다 (BR-06 계열이 다르다)."""
    template = Path(__file__).parents[1] / "templates" / "project" / "sf.toml"
    (tmp_path / "sf.toml").write_text(
        template.read_text(encoding="utf-8").replace("{{project}}", PKG), encoding="utf-8"
    )
    author, config = review_config(Project(tmp_path, PKG), None)
    assert (author, config) == (
        AUTHOR,
        cli.ReviewModelConfig(REVIEWER, "llama.cpp", "http://127.0.0.1:8082"),
    )
    ensure_different_family(author, config.name)
