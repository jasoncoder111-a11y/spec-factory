"""T-29 증거 묶음 파일의 내용: 추적표, SBOM, 재현 정보, 승인, 실행 로그, 요약 보고서, 반입 목록.

관련: T-29, F-10, AC-10.1~10.4, PRD §7.4, WF-F09, BR-22, SC-05.7. 설계:
sf-pilot/t29-design.md §2·§3.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 픽스처는 test_t29_evidence_pack.py.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest

from tests import test_t29_evidence_pack as pack_tests
from tests.test_t26_build_kit import PKG
from tests.test_t29_evidence_pack import MEMO, _load, _pack, _rows

make = pack_tests.make

SHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


@pytest.fixture
def built(make: Any, capsys: pytest.CaptureFixture[str]) -> tuple[dict[str, Any], Path]:
    world = make()
    return world, _pack(world, capsys)


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _cell(cell: ElementTree.Element, shared: list[str]) -> str:
    if cell.get("t") == "inlineStr":
        return "".join(t.text or "" for t in cell.iter(f"{SHEET_NS}t"))
    value = cell.findtext(f"{SHEET_NS}v") or ""
    return shared[int(value)] if cell.get("t") == "s" else value


def _workbook(path: Path) -> dict[str, list[list[str]]]:
    """시트 이름 → 행(칸 글자). 표준 라이브러리로 읽는다."""
    with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as z:
        assert z.testzip() is None and "[Content_Types].xml" in z.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ElementTree.fromstring(z.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(f"{SHEET_NS}t")) for si in root]
        rels = ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        targets = {r.get("Id"): str(r.get("Target")) for r in rels}
        sheets = {}
        for sheet in ElementTree.fromstring(z.read("xl/workbook.xml")).iter(f"{SHEET_NS}sheet"):
            target = targets[sheet.get(f"{REL_NS}id")].lstrip("/")
            part = target if target.startswith("xl/") else f"xl/{target}"
            data = ElementTree.fromstring(z.read(part))
            sheets[str(sheet.get("name"))] = [
                [_cell(c, shared) for c in row.iter(f"{SHEET_NS}c")]
                for row in data.iter(f"{SHEET_NS}row")
            ]
    return sheets


# ---------------------------------------------------------------- 추적표


def test_traceability_json_items_have_hashes(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, BR-22, 설계 §2: items 는 {key,kind,title,hash}, hash 는 공장 DB 의 항목 해시."""
    world, pack = built
    items = {i["key"]: i for i in _load(pack / "traceability.json")["items"]}
    stored = dict(_rows(world, "SELECT item_key, content_hash FROM spec_item"))
    assert {"BR-01", "BR-02", "FR-01", "FR-02", "US-01", "SC-01", "API-01"} <= set(items)
    for key, item in items.items():
        assert item["hash"] == stored[key] and item["kind"] == key.split("-")[0]
    assert items["FR-01"]["title"] == "대출 등록"


def test_traceability_rows_follow_links(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, AC-10.1, PRD §7.4: FR 마다 br 이 빈 행과 이어진 BR 마다 한 행."""
    _, pack = built
    rows = _load(pack / "traceability.json")["rows"]
    keys = {"br", "fr", "us", "sc", "wf", "api", "ent", "code", "tests", "verdict"}
    assert all(set(r) == keys for r in rows)
    pairs = [(r["fr"], r["br"] or "") for r in rows]
    assert sorted(pairs) == [("FR-01", ""), ("FR-01", "BR-01"), ("FR-02", ""), ("FR-02", "BR-02")]
    # BR 행은 그 FR 의 빈 행 아래에 온다.
    assert pairs.index(("FR-01", "")) < pairs.index(("FR-01", "BR-01"))
    assert pairs.index(("FR-02", "")) < pairs.index(("FR-02", "BR-02"))
    own = {r["fr"]: r for r in rows if not r["br"]}
    assert "test_register_loan_keeps_record" in _dumps(own["FR-01"]["tests"])
    assert "test_sc01_register_then_list" in _dumps(own["FR-01"]["tests"])
    assert "test_list_shows_loans" in _dumps(own["FR-02"]["tests"])  # US-02 로 닿는다
    assert "loans/services.py" in _dumps(own["FR-01"]["code"])
    assert own["FR-01"]["verdict"] == own["FR-02"]["verdict"] == "통과"
    first = next(r for r in rows if r["br"] == "BR-01")
    assert "US-01" in first["us"] and "API-01" in first["api"]
    assert isinstance(first["code"], list) and "loans/services.py" in _dumps(first["code"])
    assert "test_register_loan_keeps_record" in _dumps(first["tests"])
    assert "test_list_shows_loans" not in _dumps(first["tests"])
    assert first["verdict"] == "통과"


def test_traceability_fr_without_br_has_only_blank_br_row(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §2: BR 이 없는 FR 은 br 이 빈 한 행뿐이고 code·tests 는 FR 의 것."""
    specs = pack_tests._specs()
    prd = specs["2-PRD.md"].replace("\n  BR-02 를 지킨다", "")
    world = make({"docs/2-PRD.md": prd})
    rows = _load(_pack(world, capsys) / "traceability.json")["rows"]
    (row,) = [r for r in rows if r["fr"] == "FR-02"]
    assert not row["br"] and row["verdict"] == "통과"
    assert "test_list_shows_loans" in _dumps(row["tests"])


def test_traceability_tests_list_has_suite_refs_verdict(
    built: tuple[dict[str, Any], Path],
) -> None:
    """T-29, 설계 §2: tests 는 {id,suite,refs,verdict}. backend 와 E2E 시험이 모두 있다."""
    _, pack = built
    tests = _load(pack / "traceability.json")["tests"]
    assert all(set(t) == {"id", "suite", "refs", "verdict"} for t in tests)

    def one(name: str) -> dict[str, Any]:
        (found,) = [t for t in tests if name in t["id"]]
        return dict(found)

    assert "FR-01" in one("test_register_loan_keeps_record")["refs"]
    assert "US-02" in one("test_list_shows_loans")["refs"]
    assert "FR-01" in one("test_sc01_register_then_list")["refs"]
    assert "e2e" in one("test_sc01_register_then_list")["suite"].lower()
    assert "API-01" in one("test_post_loan_returns_created")["refs"]
    assert one("test_list_page_size")


def test_traceability_xlsx_has_two_sheets_with_rows(
    built: tuple[dict[str, Any], Path],
) -> None:
    """T-29, PRD §7.4: 시트 "추적표"·"시험", 추적표에 BR·FR 행, 시험에 시험 이름."""
    _, pack = built
    book = _workbook(pack / "traceability.xlsx")
    assert {"추적표", "시험"} <= set(book)
    table = book["추적표"]
    assert len(table) >= 5  # 머리 + FR 마다 빈 행과 BR 행
    for br, fr in (("BR-01", "FR-01"), ("BR-02", "FR-02")):
        (row,) = [r for r in table if br in r]
        assert fr in _dumps(row)
    tests = _dumps(book["시험"])
    for name in ("test_register_loan_keeps_record", "test_sc01_register_then_list"):
        assert name in tests


def test_traceability_xlsx_opens_in_openpyxl(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, AC-10.2: openpyxl 이 있으면 그것으로도 열린다."""
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.load_workbook(built[1] / "traceability.xlsx", read_only=True)
    assert {"추적표", "시험"} <= set(book.sheetnames)


# ---------------------------------------------------------------- 시험·분석·SBOM·라이선스


def test_junit_coverage_and_screenshots_are_copied(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, PRD §7.4: backend·E2E JUnit, 커버리지, E2E 관문 스크린샷."""
    world, pack = built
    info = world["releases"]["0.1.0"]
    assert "test_register_loan_keeps_record" in _text(pack / "junit" / "backend.xml")
    assert "test_sc01_register_then_list" in _text(pack / "junit" / "e2e.xml")
    assert "TOTAL 87%" in _text(pack / "junit" / "coverage.txt")
    shot = (pack / "screenshots" / "sc01.png").read_bytes()
    assert shot == (info["e2e"] / "screenshots" / "sc01.png").read_bytes()


def test_checks_json_lists_gate_checks(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, PRD §7.4, 설계 §2: 관문별 검사 번호·이름·도구·버전·판정·지표."""
    text = _dumps(_load(built[1] / "analysis" / "checks.json"))
    for needle in ("backend", "e2e", "build", "ruff", "bandit", "netguard", "9.8.7", "위반 0",
                   "외부 연결 시도 0건", "패키지 실행 시험", "pass"):  # fmt: skip
        assert needle in text, needle


def test_sbom_is_cyclonedx_16_with_sf_properties(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, PRD §7.4: CycloneDX 1.6 JSON, 구성과 판정·쓰임·출처·승인자 속성."""
    bom = _load(built[1] / "sbom.cdx.json")
    assert bom["bomFormat"] == "CycloneDX" and bom["specVersion"] == "1.6"
    components = {c["name"]: c for c in bom["components"]}
    assert {"Django", "mpl-lib"} <= set(components)
    assert components["Django"]["version"] == "5.2.1"
    assert "BSD-3-Clause" in _dumps(components["Django"]["licenses"])
    props = {p["name"]: p["value"] for p in components["mpl-lib"]["properties"]}
    assert props["sf:verdict"] == "conditional" and props["sf:use"] == "runtime"
    assert props["sf:source"] == "wheel" and props["sf:approved_by"] == "이품질"


def test_notices_and_licenses_come_from_the_kit(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, PRD §7.4, BR-28: 고지 파일과 라이선스 전문은 빌드 묶음 release/ 의 것."""
    world, pack = built
    release = world["releases"]["0.1.0"]["kit"] / "release"
    for rel in ("THIRD_PARTY_NOTICES.txt", "licenses/Django-5.2.1.txt"):
        assert (pack / rel).read_bytes() == (release / rel).read_bytes()


def test_bundle_list_hash_equals_release_bundle(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, BR-19, 설계 §2: bundle/SHA256SUMS.txt 는 BOM 과 함께 써서 해시가 bundle_sha256."""
    world, pack = built
    data = (pack / "bundle" / "SHA256SUMS.txt").read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    stored = _rows(world, "SELECT sha256 FROM release_bundle")[0][0]
    assert hashlib.sha256(data).hexdigest() == stored
    result = _load(pack / "bundle" / "build-result.json")
    assert result["bundle_sha256"] == stored and result["memo"] == MEMO


# ---------------------------------------------------------------- 재현·승인·로그


def test_reproduction_yaml_records_inputs_and_tools(
    built: tuple[dict[str, Any], Path],
) -> None:
    """T-29, PRD §7.4, BR-22: 문서 해시·모델·프롬프트 버전·도구 버전·Python·커밋."""
    yaml = pytest.importorskip("yaml")
    world, pack = built
    text = _dumps(yaml.safe_load(_text(pack / "reproduction.yaml")))
    hashes = [r[0] for r in _rows(world, "SELECT content_hash FROM spec_document")]
    assert len(hashes) == 8
    for needle in [*hashes, "fake-coder-9b", "f" * 64, "Q4_FAKE", "131072", "temperature",
                   "Apache-2.0", "implement-v7", "9.8.7", "pytest 9.9.9", "3.14.2",
                   world["releases"]["0.1.0"]["commit"]]:  # fmt: skip
        assert needle in text, needle


def test_approvals_json_lists_current_approvals_only(
    built: tuple[dict[str, Any], Path],
) -> None:
    """T-29, PRD §7.4, 설계 §2: 지금 문서의 승인·유효한 backend·릴리스의 final, 확인 항목·지적."""
    world, pack = built
    approvals = _load(pack / "approvals.json")
    by_stage = {a["stage"]: a for a in approvals}
    assert sorted(a["stage"] for a in approvals) == ["backend", "final", "prd"]
    keys = {"stage", "approver", "decision", "decided_at", "target", "comment", "valid", "items",
            "findings"}  # fmt: skip
    assert all(set(a) == keys for a in approvals)
    assert "옛승인자" not in _dumps(approvals)
    assert by_stage["prd"]["approver"] == "박기획"
    assert "수용 기준이 모호함" in _dumps(by_stage["prd"]["findings"])
    assert by_stage["backend"]["approver"] == "최백엔드"
    assert world["releases"]["0.1.0"]["commit"] in _dumps(by_stage["final"]["target"])
    skipped = by_stage["final"]["items"][1]
    assert skipped == {"no": 2, "text": "내부망 PC 설치를 확인한다", "result": "skipped",
                       "comment": "장비 없음"}  # fmt: skip


def test_agent_log_has_one_line_per_attempt_with_failed_checks(
    built: tuple[dict[str, Any], Path],
) -> None:
    """T-29, PRD §7.4, AC-10.4: 시도마다 한 줄, 프롬프트·응답 글, 작성자, 재시도 사유."""
    lines = _text(built[1] / "agent-log.jsonl").splitlines()
    assert len(lines) == 2
    failed, entry = sorted((json.loads(line) for line in lines), key=lambda e: e["seq"])
    keys = {"issue", "seq", "role", "author", "outcome", "prompt_version", "started_at",
            "ended_at", "prompt", "response", "failed_checks"}  # fmt: skip
    assert set(failed) == keys and set(entry) == keys
    assert failed["outcome"] == "fail"
    assert failed["failed_checks"] == [{"no": 1, "name": "테스트", "metric": "2건 실패"}]
    assert entry["failed_checks"] == []
    assert entry["seq"] == 2 and entry["role"] == "implement" and entry["author"] == "agent"
    assert entry["outcome"] == "pass" and entry["prompt_version"] == "implement-v7"
    assert "대출 등록을 구현하라" in entry["prompt"] and "구현했다" in entry["response"]


# ---------------------------------------------------------------- summary.html (WF-F09)


def _html(pack: Path) -> str:
    return _text(pack / "summary.html")


def test_summary_is_korean_with_header_cards_and_tabs(
    built: tuple[dict[str, Any], Path],
) -> None:
    """T-29, AC-10.3, WF-F09, 설계 §3: 머리·카드 4개·탭·미해결 사항."""
    world, pack = built
    html = _html(pack)
    assert re.search(r"<html[^>]*lang=[\"']?ko", html) and "utf-8" in html.lower()
    commit = world["releases"]["0.1.0"]["commit"][:7]
    for needle in (PKG, "0.1.0", commit, "반입 가능", "요구사항", "추적", "커버리지",
                   "보안", "라이선스", "구조", "승인", "사람 작성",
                   "추적표", "관문", "SBOM", "재현 정보", "미해결 사항"):  # fmt: skip
        assert needle in html, needle
    assert "100" in html and "87" in html


def test_summary_lists_unresolved_items(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, 설계 §3: 끝나지 않은 이슈, 건너뛴 확인 항목, 빌드에서 생략한 검사, 시험 없는 BR."""
    html = _html(built[1])
    tail = html[html.index("미해결 사항") :]
    for needle in ("연체 알림 미완성", "내부망 PC 설치를 확인한다", "pip-audit", "BR-02"):
        assert needle in tail, needle
    assert "대출 등록 구현" not in tail[: tail.index("BR-02")]


def test_summary_lists_documents_without_current_approval(
    built: tuple[dict[str, Any], Path],
) -> None:
    """T-29, 설계 §4: 현재 판의 승인이 없는 문서는 미해결 사항에 적는다."""
    html = _html(built[1])
    tail = html[html.index("미해결 사항") :]
    assert "architecture" in tail or "아키텍처" in tail


def test_summary_loads_nothing_from_outside(built: tuple[dict[str, Any], Path]) -> None:
    """T-29, 설계 §3: 파일 하나. 외부 주소나 다른 파일의 스크립트·스타일을 불러오지 않는다."""
    html = _html(built[1])
    loading = r"\b(?:src|href|srcset|action|poster|data)\s*=\s*[\"']?\s*(?:https?:)?//"
    assert not re.search(loading, html, re.I)
    assert not re.search(r"url\(\s*[\"']?\s*(?:https?:)?//", html, re.I)
    assert "@import" not in html
    assert not re.search(r"<script[^>]*\bsrc\s*=", html, re.I)
    assert not re.search(r"<link[^>]*stylesheet", html, re.I)


def test_summary_has_inline_filter_script_and_print_rule(
    built: tuple[dict[str, Any], Path],
) -> None:
    """T-29, WF-F09: 추적표 검색·필터는 문서 안 스크립트, 인쇄 규칙으로 모든 탭이 펼쳐진다."""
    html = _html(built[1])
    assert re.search(r"<script\b[^>]*>", html) and re.search(r"<input\b|<select\b", html)
    assert "@media print" in html


def test_summary_escapes_values(make: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """T-29, 설계 §3: 모든 값은 HTML 이스케이프 (FR 제목의 <script>, 승인 의견의 <img>)."""
    world = make(fr2_title="<script>alert(1)</script> 조회")
    html = _html(_pack(world, capsys))
    assert "<script>alert(1)" not in html
    assert "<img src=x" not in html
    assert "&lt;script&gt;alert(1)" in html


def test_summary_of_second_release_shows_diff(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, AC-10.5, PRD §7.4: 요약 보고서에 이전 버전과의 차이 탭."""
    world = make()
    _pack(world, capsys)
    pack_tests._change_for_v2(world)
    pack_tests._next_release(world, "0.2.0", 2)
    capsys.readouterr()
    html = _html(_pack(world, capsys))
    for needle in ("이전 버전과 차이", "0.1.0", "BR-03", "backend/apps/loans/overdue.py"):
        assert needle in html, needle
