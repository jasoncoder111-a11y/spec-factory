"""T-09 sf check 명령·check_spec 유스케이스 테스트 (실제 SQLite, 지어낸 문서 8종).

관련: T-09, F-04, AC-04.1~04.3, BR-05, NFR-15, WF-F02, 7-cli-spec §1·§6.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
구현이 맞춰야 할 것: `sf check [--doc <종류>] [--json] [--verbose] [--project]`,
sf.spec.services.check_spec(repo, package_name, files, clock=...),
sf.spec.domain.DocumentsNotApproved(kinds).
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sf.adapters.store import SqliteSpecRepository, open_store
from sf.cli import main
from sf.spec.domain import DOCUMENT_KINDS, DocumentsNotApproved
from sf.spec.services import check_spec, ingest_package
from tests.t09_docs import DOMAIN, ERD, PRD, SCENARIO, appended, line_of, replaced, valid_docs

PKG = "demo"
NOW = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
VIOLATION_LINE = re.compile(r"^ +(\S+\.(?:md|json)):(\S+)  (.+)$")


def _make_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    docs: dict[str, str],
    not_approved: tuple[str, ...] = (),
) -> Path:
    """프로젝트 폴더(sf.toml·docs/)와, 문서가 반입돼 approved 인 공장 DB (not_approved 는 draft)."""
    monkeypatch.setenv("SF_DB", str(tmp_path / "state" / "factory.db"))
    root = tmp_path / "work" / PKG
    (root / "docs").mkdir(parents=True)
    (root / "sf.toml").write_text(f'[project]\nname = "{PKG}"\n', encoding="utf-8")
    for name, text in docs.items():
        (root / "docs" / name).write_text(text, encoding="utf-8")
    monkeypatch.chdir(root)
    conn = open_store(tmp_path / "state" / "factory.db")
    try:
        ingest_package(SqliteSpecRepository(conn), PKG, str(root), docs, clock=lambda: NOW)
        conn.execute("UPDATE spec_document SET status = 'approved'")
        for kind in not_approved:
            conn.execute("UPDATE spec_document SET status = 'draft' WHERE kind = ?", (kind,))
        conn.commit()
    finally:
        conn.close()
    return root


def _db(tmp_path: Path) -> sqlite3.Connection:
    return open_store(tmp_path / "state" / "factory.db")


def _checks(tmp_path: Path) -> list[tuple[str, int, str, str]]:
    conn = _db(tmp_path)
    try:
        rows = conn.execute(
            "SELECT verdict, violation_count, package_hash, report_path FROM spec_check"
            " ORDER BY created_at, id"
        ).fetchall()
        return [(r[0], r[1], r[2], r[3]) for r in rows]
    finally:
        conn.close()


def _count(tmp_path: Path, table: str) -> int:
    conn = _db(tmp_path)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608
    finally:
        conn.close()


def _run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = main(["check", *args])
    return code, capsys.readouterr().out


def _screen_violations(out: str) -> set[tuple[str, str]]:
    found = (VIOLATION_LINE.match(line) for line in out.splitlines())
    return {(f"{m.group(1)}:{m.group(2)}", m.group(3).strip()) for m in found if m}


def _two_violations() -> dict[str, str]:
    """R-03 (US-01 에 SC 없음) 1건 + R-07 (BR-01 에 검증 근거 없음) 1건."""
    docs = replaced(valid_docs(), SCENARIO, "관련: US-01", "관련: FR-01")
    for line in (
        "- 제약조건: 학번 유일\n",
        "- 검증 코드: validate_student_no\n",
        "- 테스트: test_student_no_unique\n",
    ):
        docs = replaced(docs, DOMAIN, line, "")
    return docs


def _seven_violations() -> dict[str, str]:
    """BR-02~BR-07 여섯 개가 검증 근거 없이 정의돼 R-07 위반 6건."""
    extra = "".join(f"\n**BR-0{n}** 규칙 {n}\n" for n in range(2, 8))
    return appended(valid_docs(), DOMAIN, extra)


# ---------------------------------------------------------------- 위반 없음


def test_check_clean_package_exits_0_records_pass_and_points_to_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, AC-04.1, WF-F02: 위반 0이면 종료 0, pass 행, 규칙 9개 통과, 다음: sf plan."""
    _make_project(tmp_path, monkeypatch, valid_docs())
    code, out = _run(capsys)
    lines = out.splitlines()
    assert code == 0
    assert re.match(rf"^sf check · {PKG} · RUN-\d{{8}}-\d+$", lines[0])
    for n in range(1, 10):
        assert any(x.startswith("[통과]") and f"R-0{n}" in x for x in lines), f"R-0{n}: {out}"
    assert "[실패]" not in out
    assert "요약: 규칙 9개 모두 통과" in lines
    assert lines[-1] == "다음: sf plan"
    ((verdict, count, package_hash, report_path),) = _checks(tmp_path)
    assert (verdict, count) == ("pass", 0)
    assert re.fullmatch(r"[0-9a-f]{64}", package_hash)
    assert report_path != ""
    assert _count(tmp_path, "spec_item") == 8


# ---------------------------------------------------------------- 위반 있음


def test_check_with_violations_exits_1_shows_file_line_and_records_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, AC-04.1, AC-04.2, WF-F02: 위반이 있으면 종료 1, 파일:줄 보고, spec_check fail 행."""
    docs = _two_violations()
    _make_project(tmp_path, monkeypatch, docs)
    code, out = _run(capsys)
    lines = out.splitlines()
    assert code == 1
    assert any(x.startswith("[실패]") and "R-03" in x and "1건" in x for x in lines)
    assert any(x.startswith("[실패]") and "R-07" in x and "1건" in x for x in lines)
    assert any(x.startswith("[통과]") and "R-01" in x for x in lines)
    shown = _screen_violations(out)
    assert {where for where, _ in shown} == {
        f"{PRD}:{line_of(docs[PRD], '**US-01**')}",
        f"{DOMAIN}:{line_of(docs[DOMAIN], '**BR-01**')}",
    }
    assert any("US-01" in message for _, message in shown)
    assert "요약: 규칙 9개 중 7개 통과, 위반 2건" in lines
    assert lines[-1].startswith("다음:") and "sf plan" not in lines[-1]
    ((verdict, count, _, _),) = _checks(tmp_path)
    assert (verdict, count) == ("fail", 2)


def test_check_twice_same_input_gives_same_result_and_two_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, AC-04.3: 같은 입력으로 두 번 돌리면 같은 판정·해시·위반 수, 기록은 두 행."""
    _make_project(tmp_path, monkeypatch, _two_violations())
    first_code, first_out = _run(capsys)
    second_code, second_out = _run(capsys)
    assert first_code == second_code == 1
    assert _screen_violations(first_out) == _screen_violations(second_out) != set()
    rows = _checks(tmp_path)
    assert len(rows) == 2
    assert rows[0][:3] == rows[1][:3]


# ---------------------------------------------------------------- 문서 미승인


def test_check_unapproved_document_exits_3_names_document_and_records_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, WF-F02, BR-05: 승인 안 된 문서가 있으면 점검하지 않고 문서 이름을 보여 종료 3."""
    _make_project(tmp_path, monkeypatch, valid_docs(), not_approved=("erd",))
    code, out = _run(capsys)
    lines = out.splitlines()
    assert code == 3
    assert any(x.startswith("[실패]") and ERD in x for x in lines)
    assert lines[-1].startswith("다음:")
    assert _checks(tmp_path) == []


def test_check_spec_unapproved_raises_documents_not_approved_with_kinds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-09, WF-F02: check_spec 은 승인 안 된 문서 종류를 담은 DocumentsNotApproved 를 낸다."""
    docs = valid_docs()
    _make_project(tmp_path, monkeypatch, docs, not_approved=("erd", "plan"))
    conn = _db(tmp_path)
    try:
        with pytest.raises(DocumentsNotApproved) as caught:
            check_spec(SqliteSpecRepository(conn), PKG, docs, clock=lambda: NOW)
    finally:
        conn.close()
    assert set(caught.value.kinds) == {"erd", "plan"}
    assert _checks(tmp_path) == []


def test_check_spec_records_check_with_injected_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-09, AC-04.3, ERD spec_check: 주입한 시계의 시각으로 pass 행이 남는다."""
    docs = valid_docs()
    _make_project(tmp_path, monkeypatch, docs)
    conn = _db(tmp_path)
    try:
        check_spec(SqliteSpecRepository(conn), PKG, docs, clock=lambda: NOW)
        conn.commit()
        row = conn.execute("SELECT created_at, verdict FROM spec_check").fetchone()
    finally:
        conn.close()
    assert row[0].startswith("2027-01-04T09:00:00")
    assert row[1] == "pass"


# ---------------------------------------------------------------- --json


def test_check_json_items_match_screen_violations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, NFR-15: --json 위반은 화면 위반과 같은 내용(위치·설명)이고 종료 코드도 같다."""
    _make_project(tmp_path, monkeypatch, _two_violations())
    screen_code, screen_out = _run(capsys)
    json_code, json_out = _run(capsys, "--json")
    envelope = json.loads(json_out)
    assert envelope["schema"] == "sf.v1" and envelope["command"] == "check"
    assert envelope["project"] == PKG
    assert envelope["exit_code"] == json_code == screen_code == 1
    assert envelope["verdict"] == "fail"
    violations = [i for i in envelope["items"] if "location" in i]
    assert {
        (f"{i['location']['file']}:{i['location']['line']}", i["message"]) for i in violations
    } == (_screen_violations(screen_out))
    assert sorted(i["rule"] for i in violations) == ["R-03", "R-07"]
    assert {i["ref"] for i in violations} == {"US-01", "BR-01"}
    assert all(i["verdict"] == "fail" for i in violations)
    assert {"documents", "items", "links"} <= set(envelope["data"])


def test_check_json_clean_package_next_is_sf_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, NFR-15: 위반 0 의 --json 은 verdict pass, exit_code 0, next 가 sf plan."""
    _make_project(tmp_path, monkeypatch, valid_docs())
    code, out = _run(capsys, "--json")
    envelope = json.loads(out)
    assert code == envelope["exit_code"] == 0
    assert (envelope["verdict"], envelope["next"]) == ("pass", "sf plan")
    assert [i for i in envelope["items"] if "location" in i] == []


# ---------------------------------------------------------------- 5개 초과 생략


def test_check_more_than_five_violations_screen_omits_json_has_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, 7-cli-spec §1.2: 실패가 5개를 넘으면 화면은 5개와 생략 표시, --json 은 전부."""
    _make_project(tmp_path, monkeypatch, _seven_violations())
    code, out = _run(capsys)
    assert code == 1
    assert len(_screen_violations(out)) == 5
    assert "1건 더" in out and "--verbose" in out
    assert any(x.startswith("[실패]") and "R-07" in x and "6건" in x for x in out.splitlines())
    _, verbose_out = _run(capsys, "--verbose")
    assert len(_screen_violations(verbose_out)) == 6
    _, json_out = _run(capsys, "--json")
    assert len([i for i in json.loads(json_out)["items"] if "location" in i]) == 6
    assert _checks(tmp_path)[0][:2] == ("fail", 6)


# ---------------------------------------------------------------- --doc


def test_check_doc_option_shows_only_that_documents_violations_but_records_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, 7-cli-spec: --doc prd 는 그 문서의 위반만 보여 주고 점검 기록은 전체 기준이다."""
    _make_project(tmp_path, monkeypatch, _two_violations())
    code, out = _run(capsys, "--doc", "prd")
    assert code == 1
    assert {w.split(":")[0] for w, _ in _screen_violations(out)} == {PRD}
    _, json_out = _run(capsys, "--doc", "prd", "--json")
    shown = [i for i in json.loads(json_out)["items"] if "location" in i]
    assert {i["location"]["file"] for i in shown} == {PRD}
    assert {row[:2] for row in _checks(tmp_path)} == {("fail", 2)}


def test_check_unknown_doc_option_exits_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-09, 7-cli-spec §1: 모르는 문서 이름은 사용 오류(종료 3)이고 기록하지 않는다."""
    _make_project(tmp_path, monkeypatch, valid_docs())
    code, out = _run(capsys, "--doc", "nonsense")
    assert code == 3
    assert "[실패]" in out
    assert _checks(tmp_path) == []


def test_check_doc_kinds_are_the_eight_document_kinds() -> None:
    """T-09: --doc 에 쓰는 이름은 문서 종류 8종(domain·prd·…·plan)이다."""
    assert set(DOCUMENT_KINDS.values()) == {
        "domain",
        "prd",
        "scenario",
        "wireframe",
        "architecture",
        "erd",
        "swagger",
        "plan",
    }
