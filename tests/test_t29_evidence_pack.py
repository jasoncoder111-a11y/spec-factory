"""T-29 `sf evidence` 증거 묶음: 명령 끝까지 (시범 프로젝트, 공장 DB, CLI).

관련: T-29, F-10, AC-10.1~10.5, PRD §7.4, WF-F09, ERD evidence_pack, BR-19·BR-20·BR-22·BR-23,
SC-05.7, SC-07.5. 설계: sf-pilot/t29-design.md.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.

조립 지점 (설계 §4): `sf.cli.make_release_tests`(가짜로 바꿔 JUnit 을 쓴다), `sf.cli._now`.
명세는 `ingest_package`, 빌드 결과는 `sf evidence --import` 로 넣고, git 은 실제 git 을 쓴다.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr

import pytest

import sf.cli as cli
from sf.adapters.store import SqliteSpecRepository, open_store
from sf.spec.services import ingest_package
from tests.test_t26_build_kit import NOW, PKG, SF_TOML, _commit, _git, _write

ROOT = Path(__file__).resolve().parents[1]
BOM = b"\xef\xbb\xbf"
MEMO = "빌드 PC 1호기, 인터넷 차단"
NEXT_RE = re.compile(
    r"^다음: evidence/(RUN-\d{8}-\d+)/summary\.html 을 검토하고 evidence/ 를 커밋$"
)

UNIT = "backend/apps/loans/tests/unit/test_loans.py"
API = "backend/apps/loans/tests/api/test_api.py"
E2E = "e2e/test_sc01.py"
SERVICES = "backend/apps/loans/services.py"

UNIT_TEXT = '''"""대출 업무 시험."""

import pytest


def test_register_loan_keeps_record():
    """FR-01, BR-01 대출 등록."""


class TestLoanList:
    def test_list_shows_loans(self):
        """US-02 목록."""


@pytest.mark.parametrize("size", [1, 2])
def test_list_page_size(size):
    """목록 쪽수."""
'''
API_TEXT = '''def test_post_loan_returns_created():
    """API-01 등록 응답."""
'''
E2E_TEXT = '''def test_sc01_register_then_list():
    """SC-01, FR-01."""
'''
SERVICES_TEXT = """# BR-01, FR-01 대출 등록
def register_loan(name):
    return name
"""


def _doc(version: str, body: str) -> str:
    return f"# 문서\n\n| 항목 | 값 |\n| --- | --- |\n| 버전 | {version} |\n\n## 내용\n\n{body}\n"


def _swagger(version: str = "v0.1") -> str:
    op = {"operationId": "API-01", "summary": "대출 등록 API", "x-req": ["FR-01", "US-01"]}
    body = {"openapi": "3.0.3", "info": {"title": "loans", "version": version},
            "paths": {"/loans": {"post": op}}}  # fmt: skip
    return json.dumps(body, ensure_ascii=False, indent=2)


def _specs(fr2_title: str = "대출 조회") -> dict[str, str]:
    """문서 8종. FR-01→BR-01, FR-02→BR-02, US-0n→FR-0n, API-01→FR-01."""
    return {
        "1-domain-definition.md": _doc("v0.1", "- **BR-01** 대출에는 이름이 있다\n"
                                               "- **BR-02** 목록은 새 것부터 보인다"),
        "2-PRD.md": _doc("v0.1", "- **FR-01** 대출 등록\n  BR-01 을 지킨다\n"
                                 f"- **FR-02** {fr2_title}\n  BR-02 를 지킨다\n"
                                 "- **US-01** 등록한다 (관련 FR-01)\n  - [ ] 저장된다\n"
                                 "- **US-02** 조회한다 (관련 FR-02)\n  - [ ] 보인다"),
        "3-user-scenario.md": _doc("v0.1", "- **SC-01** 등록하고 본다 (US-01, US-02)"),
        "4-wireframes.md": _doc("v0.1", "- **WF-01** 대출 화면 (US-01)"),
        "5-architecture.md": _doc("v0.1", "계층 구조 설명"),
        "6-erd.md": _doc("v0.1", "- **ENT-01** 대출 (BR-01)"),
        "7-swagger.json": _swagger(),
        "8-plan.md": _doc("v0.1", "- [x] T-01 대출 등록 (FR-01)"),
    }  # fmt: skip


# ---------------------------------------------------------------- 가짜 시험 실행


def _cases(src: Path) -> list[tuple[str, str]]:
    """푼 소스의 backend 시험 함수를 (classname, name) 으로 (설계 §4 JUnit 대응)."""
    found: list[tuple[str, str]] = []
    backend = src / "backend"
    for path in sorted(backend.glob("apps/*/tests/**/test_*.py")):
        module = ".".join(path.relative_to(backend).with_suffix("").parts)
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
                found.append((module, node.name))
            elif isinstance(node, ast.ClassDef):
                methods = (f.name for f in node.body if isinstance(f, ast.FunctionDef))
                owner = f"{module}.{node.name}"
                found.extend((owner, name) for name in methods if name.startswith("test_"))
    return found


def _junit(cases: list[tuple[str, str]], outcomes: dict[str, str]) -> str:
    lines: list[str] = []
    for classname, name in cases:
        outcome = outcomes.get(name)
        inner = {"fail": '<failure message="assert"/>', "error": '<error message="boom"/>',
                 "skip": '<skipped message="later"/>'}.get(outcome or "", "")  # fmt: skip
        shown = [f"{name}[1]", f"{name}[2]"] if name == "test_list_page_size" else [name]
        lines.extend(f"<testcase classname={quoteattr(classname)} name={quoteattr(n)} "
                     f'time="0.01">{inner}</testcase>' for n in shown)  # fmt: skip
    body = "".join(lines)
    return (f'<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" '
            f'tests="{len(lines)}">{body}</testsuite></testsuites>\n')  # fmt: skip


class FakeReleaseTests:
    """ReleaseTests 가짜: 푼 소스를 읽어 JUnit·출력·커버리지를 쓴다."""

    def __init__(self, world: dict[str, Any]) -> None:
        self.world = world
        self.sources: list[dict[str, str]] = []

    def run(self, src: Path, out_dir: Path) -> Any:
        from sf.release.ports import TestRun

        self.sources.append({p.relative_to(src).as_posix(): p.read_text(encoding="utf-8")
                             for p in src.rglob("*") if p.is_file() and ".git" not in p.parts
                             and p.suffix in {".py", ".md", ".json", ".toml"}})  # fmt: skip
        out_dir.mkdir(parents=True, exist_ok=True)
        outcomes = self.world["outcomes"]
        cases = _cases(src)
        (out_dir / "backend.xml").write_text(_junit(cases, outcomes), encoding="utf-8")
        root, home = self.world["root"], self.world["home"]
        (out_dir / "backend-output.txt").write_text(
            f"rootdir: {root}/backend\ncache: {home}/.cache/pip\n{len(cases)} collected\n",
            encoding="utf-8",
        )
        (out_dir / "coverage.txt").write_text(f"{root}/{SERVICES}  87%\nTOTAL 87%\n",
                                              encoding="utf-8")  # fmt: skip
        code = 1 if any(v in ("fail", "error") for v in outcomes.values()) else 0
        return TestRun(exit_code=code, coverage=87.0, tool_version="pytest 9.9.9")


# ---------------------------------------------------------------- 시범 프로젝트·공장 DB


def _sql(world: dict[str, Any], sql: str, *values: Any) -> None:
    conn = open_store(world["db"])
    conn.execute(sql, values)
    conn.commit()
    conn.close()


def _rows(world: dict[str, Any], sql: str) -> list[tuple[Any, ...]]:
    conn = open_store(world["db"])
    try:
        return [tuple(r) for r in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def _ingest(world: dict[str, Any], when: datetime = NOW) -> None:
    docs = world["root"] / "docs"
    files = {p.name: p.read_text(encoding="utf-8") for p in docs.iterdir() if p.is_file()}
    conn = open_store(world["db"])
    ingest_package(SqliteSpecRepository(conn), PKG, str(world["root"]), files, lambda: when)
    conn.commit()
    conn.close()


def _approval(world: dict[str, Any], row: dict[str, Any]) -> str:
    world["serial"] += 1
    key = f"appr{world['serial']}"
    _sql(world, "INSERT INTO approval (id, created_at, stage, target_kind, target_ref, "
         "target_hash, approver, decision, comment, decided_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
         key, row["at"], row["stage"], row["kind"], row["ref"], row["hash"],
         row.get("approver", "이품질"), row.get("decision", "approved"), row.get("comment"),
         row["at"])  # fmt: skip
    return key


def _check_item(world: dict[str, Any], approval: str, item: tuple[Any, ...]) -> None:
    """item: (번호, 글, 결과, 의견)."""
    _sql(world, "INSERT INTO approval_check_item (id, created_at, approval_id, item_no, "
         "item_text, result, comment) VALUES (?,?,?,?,?,?,?)",
         f"{approval}-{item[0]}", NOW.isoformat(), approval, *item)  # fmt: skip


def _gate(world: dict[str, Any], gate: str, run: str, commit: str,
          checks: list[tuple[int, str, str, str, str]]) -> None:  # fmt: skip
    """통과한 관문 한 건. checks: (번호, 이름, 도구, 지표, 원문 파일 이름)."""
    at = (NOW - timedelta(days=1) + timedelta(seconds=world["serial"])).isoformat()
    world["serial"] += 1
    _sql(world, "INSERT INTO run (id, created_at, run_key, kind, device, commit_sha, started_at, "
         "ended_at, verdict) VALUES (?,?,?,'gate','mac',?,?,?,'pass')",
         run, at, run, commit, at, at)  # fmt: skip
    _sql(world, "INSERT INTO gate_result (id, created_at, run_id, gate, commit_sha, verdict) "
         "VALUES (?,?,?,?,?,'pass')", f"g-{run}", at, run, gate, commit)  # fmt: skip
    folder = world["root"] / ".sf" / "runs" / run / gate
    folder.mkdir(parents=True, exist_ok=True)
    for no, name, tool, metric, file in checks:
        (folder / file).write_text(f"{tool} 원문\n{world['root']}/{SERVICES}:1\n"
                                   f"{world['home']}/.cache/tool\n", encoding="utf-8")  # fmt: skip
        _sql(world, "INSERT INTO check_result (id, created_at, gate_result_id, check_no, "
             "check_name, tool, tool_version, verdict, metric, output_path) "
             "VALUES (?,?,?,?,?,?,'9.8.7','pass',?,?)",
             f"c-{run}-{no}", at, f"g-{run}", no, name, tool, metric,
             f".sf/runs/{run}/{gate}/{file}")  # fmt: skip


def _e2e_gate(world: dict[str, Any], run: str, commit: str) -> Path:
    _gate(world, "e2e", run, commit,
          [(15, "네트워크 차단", "netguard", "외부 연결 시도 0건", "net-blocked.log"),
           (16, "E2E", "pytest", "1 passed", "pytest.txt")])  # fmt: skip
    folder: Path = world["root"] / ".sf" / "runs" / run / "e2e"
    cases = [("e2e.test_sc01", "test_sc01_register_then_list")]
    (folder / "junit.xml").write_text(_junit(cases, world["e2e_outcomes"]), encoding="utf-8")
    (folder / "screenshots").mkdir()
    (folder / "screenshots" / "sc01.png").write_bytes(b"\x89PNG fake " + run.encode())
    return folder


def _kit_folder(world: dict[str, Any], version: str, commit: str) -> Path:
    """T-26·T-28 모양의 빌드 묶음: sbom.json, release/…, SHA256SUMS."""
    kit: Path = world["tmp"] / "kits" / version
    components = [
        {"name": "Django", "version": "5.2.1", "license": "BSD-3-Clause", "source": "wheel",
         "use": "runtime", "verdict": "allowed", "approved_by": None, "metadata_license": None},
        {"name": "mpl-lib", "version": "3.1.0", "license": "MPL-2.0", "source": "wheel",
         "use": "runtime", "verdict": "conditional", "approved_by": "이품질",
         "metadata_license": None},
    ]  # fmt: skip
    sbom = {"commit": commit, "version": version, "python": "3.14.2", "components": components,
            "summary": {"allowed": 1, "conditional": 1, "approved": 1, "unknown": 0,
                        "forbidden": 0}}  # fmt: skip
    files = {
        "sbom.json": json.dumps(sbom, ensure_ascii=False, indent=2),
        "release/THIRD_PARTY_NOTICES.txt": f"{PKG} {version} 오픈소스 고지\nDjango 5.2.1\n",
        "release/licenses/Django-5.2.1.txt": "장고 라이선스 전문\n",
        "release/README.txt": "설치 설명서\n",
        "src/backend/manage.py": "# 소스\n",
    }
    for rel, text in files.items():
        _write(kit, rel, text)
    sums = "".join(f"{hashlib.sha256((kit / rel).read_bytes()).hexdigest()}  {rel}\n"
                   for rel in sorted(files))  # fmt: skip
    (kit / "SHA256SUMS").write_text(sums, encoding="utf-8")
    return kit


def _release(world: dict[str, Any], version: str, *, imported: bool = True,
             days: int = 0) -> dict[str, Any]:  # fmt: skip
    """지금 HEAD 를 릴리스로: final 승인·release·build_kit·E2E 관문, 그리고 빌드 결과 가져오기."""
    commit = _git(world["root"], "rev-parse", "HEAD")
    at = (NOW + timedelta(days=days)).isoformat()
    final = _approval(world, {"at": at, "stage": "final", "kind": "commit", "ref": commit,
                              "hash": commit, "comment": f"{version} 최종 승인"})  # fmt: skip
    _check_item(world, final, (1, "핵심 시나리오를 직접 해 본다", "pass", None))
    _check_item(world, final, (2, "내부망 PC 설치를 확인한다", "skipped", "장비 없음"))
    kit = _kit_folder(world, version, commit)
    kit_sha = hashlib.sha256((kit / "SHA256SUMS").read_bytes()).hexdigest()
    package_id = _rows(world, "SELECT id FROM spec_package")[0][0]
    _sql(world, "INSERT INTO release (id, created_at, package_id, version, commit_sha, "
         "final_approval_id, status) VALUES (?,?,?,?,?,?,'kit_created')",
         f"rel-{version}", at, package_id, version, commit, final)  # fmt: skip
    _sql(world, "INSERT INTO build_kit (id, created_at, release_id, path, sha256, "
         "python_version, wheel_count) VALUES (?,?,?,?,?,'3.14.2',2)",
         f"kit-{version}", at, f"rel-{version}", str(kit), kit_sha)  # fmt: skip
    major = version.replace(".", "")
    e2e = _e2e_gate(world, f"RUN-202701{major}-1", commit)
    info = {"version": version, "commit": commit, "kit": kit, "kit_sha": kit_sha, "e2e": e2e}
    sums = f"{hashlib.sha256(version.encode()).hexdigest()}  {PKG}/{PKG}.exe\n"
    body = {
        "schema": "sf.build-result.v2", "project": PKG, "kit_sha256": kit_sha, "commit": commit,
        "built_at": "2027-02-12T10:30:00+09:00", "python": "3.14.2", "pyinstaller": "6.0.0",
        "package_sha256": hashlib.sha256(b"package " + version.encode()).hexdigest(),
        "checks": [{"no": 1, "name": "테스트", "verdict": "pass", "note": "4 passed"},
                   {"no": 8, "name": "pip-audit", "verdict": "skipped", "note": "인터넷 필요"},
                   {"no": 17, "name": "패키지 실행 시험", "verdict": "pass", "note": "SC-01"}],
        "network": {"verdict": "pass", "blocked": 0}, "memo": MEMO, "verdict": "pass",
        "failed_step": None, "bundle": f"{PKG}-{version}-win64",
        "bundle_sha256": hashlib.sha256(BOM + sums.encode()).hexdigest(), "bundle_sums": sums,
    }  # fmt: skip
    info["result"] = body
    if imported:
        path = world["tmp"] / "usb" / f"build-result-{version}.json"
        _write(path.parent, path.name, json.dumps(body, ensure_ascii=False, indent=2))
        assert cli.main(["evidence", "--import", str(path)]) == 0
        copy = _rows(world, "SELECT c.output_path FROM check_result c JOIN gate_result g ON "
                     f"g.id = c.gate_result_id WHERE g.gate = 'build' AND g.commit_sha = "
                     f"'{commit}'")[0][0]  # fmt: skip
        info["copy"] = world["root"] / copy
    world["releases"][version] = info
    return info


def _history(world: dict[str, Any]) -> None:
    """사람·에이전트 커밋과 병합 커밋 하나. backend 승인 커밋은 릴리스 커밋보다 앞선다."""
    root = world["root"]
    _commit(world, "초기 명세와 뼈대")
    _write(root, "backend/apps/loans/models.py", "# ENT-01 대출\n")
    _commit(world, "#1 테스트 작성")
    _write(root, "backend/apps/loans/views.py", "# API-01\n")
    world["backend_commit"] = _commit(world, "#1 구현 (시도 1)")
    _git(root, "checkout", "-q", "-b", "side")
    _write(root, "frontend/loans.html", "<p>대출</p>\n")
    _commit(world, "#T-02 구현 (시도 2)")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "Merge pull request #5", "side")
    _write(root, "backend/apps/loans/admin.py", "# 사람이 고침\n")
    _commit(world, "#1 오타를 손으로 고침")


def _work_records(world: dict[str, Any]) -> None:
    """이슈 2개(하나는 끝나지 않음), 모델 프로필, 에이전트 시도와 프롬프트·응답."""
    package_id = _rows(world, "SELECT id FROM spec_package")[0][0]
    at = NOW.isoformat()
    for key, number, title, state in (("T-01", 1, "대출 등록 구현", "done"),
                                      ("T-02", 2, "연체 알림 미완성", "needs_human")):  # fmt: skip
        _sql(world, "INSERT INTO issue (id, created_at, package_id, task_key, github_number, "
             "title, area, state) VALUES (?,?,?,?,?,?,'be',?)",
             f"i-{key}", at, package_id, key, number, title, state)  # fmt: skip
    _sql(world, "INSERT INTO model_profile (id, created_at, name, model_hash, quantization, "
         "context_length, sampling, license, model_card_path) VALUES "
         "('m1', ?, 'fake-coder-9b', ?, 'Q4_FAKE', 131072, ?, 'Apache-2.0', 'models/fake.md')",
         at, "f" * 64, json.dumps({"temperature": 0.2}))  # fmt: skip
    folder = ".sf/runs/RUN-20270101-1/run"
    _write(world["root"], f"{folder}/prompt.md",
           f"대출 등록을 구현하라\n작업 폴더 {world['root']}\n")  # fmt: skip
    _write(world["root"], f"{folder}/response.txt", f"구현했다 {world['home']}/.config\n")
    insert = (
        "INSERT INTO attempt (id, created_at, issue_id, seq, role, author, model_profile_id, "
        "prompt_version, prompt_path, response_path, outcome, started_at, ended_at) VALUES "
        "(?, ?, 'i-T-01', ?, 'implement', 'agent', 'm1', 'implement-v7', ?, ?, ?, ?, ?)"
    )
    prompt, response = f"{folder}/prompt.md", f"{folder}/response.txt"
    for key, seq, outcome in (("a0", 1, "fail"), ("a1", 2, "pass")):
        _sql(world, insert, key, at, seq, prompt, response, outcome, at, at)
    _failed_issue_gate(world, "a0")


def _failed_issue_gate(world: dict[str, Any], attempt: str) -> None:
    """첫 시도를 떨어뜨린 이슈 관문: 통과한 검사 하나, 실패한 검사 하나."""
    at = NOW.isoformat()
    _sql(world, "INSERT INTO run (id, created_at, run_key, kind, device, started_at, verdict) "
         "VALUES ('r-issue', ?, 'RUN-20270101-1', 'run', 'mac', ?, 'fail')", at, at)  # fmt: skip
    _sql(world, "INSERT INTO gate_result (id, created_at, run_id, attempt_id, gate, commit_sha, "
         "verdict) VALUES ('g-issue', ?, 'r-issue', ?, 'issue', ?, 'fail')",
         at, attempt, "1" * 40)  # fmt: skip
    for no, name, verdict, metric in ((3, "린트", "pass", "위반 0"),
                                      (1, "테스트", "fail", "2건 실패")):  # fmt: skip
        _sql(world, "INSERT INTO check_result (id, created_at, gate_result_id, check_no, "
             "check_name, tool, tool_version, verdict, metric, output_path) VALUES "
             "(?, ?, 'g-issue', ?, ?, 'fake-tool', '1.0', ?, ?, '.sf/runs/none.txt')",
             f"c-issue-{no}", at, no, name, verdict, metric)  # fmt: skip


def _approvals(world: dict[str, Any]) -> None:
    """현재 문서 승인 1건(지적 포함), 옛 내용의 승인 1건, 유효한 backend 승인."""
    at = (NOW - timedelta(days=3)).isoformat()
    doc_hash = _rows(world, "SELECT content_hash FROM spec_document WHERE kind = 'prd'")[0][0]
    current = _approval(world, {"at": at, "stage": "prd", "kind": "document", "ref": "2-PRD.md",
                                "hash": doc_hash, "approver": "박기획",
                                "comment": "<img src=x onerror=alert(2)> 확인"})  # fmt: skip
    _sql(world, "INSERT INTO approval_finding (id, created_at, approval_id, finding_text, "
         "decision, reason) VALUES ('f1', ?, ?, '수용 기준이 모호함', 'not_applied', '다음 판')",
         at, current)  # fmt: skip
    _approval(world, {"at": at, "stage": "prd", "kind": "document", "ref": "2-PRD.md",
                      "hash": "0" * 64, "approver": "옛승인자"})  # fmt: skip
    backend = _approval(world, {"at": at, "stage": "backend", "kind": "commit",
                                "ref": world["backend_commit"], "hash": "b" * 64,
                                "approver": "최백엔드"})  # fmt: skip
    _check_item(world, backend, (1, "스웨거에서 직접 호출한다", "pass", None))
    _gate(world, "backend", "RUN-20270105-1", world["backend_commit"],
          [(3, "린트", "ruff", "위반 0", "ruff.txt"),
           (7, "보안", "bandit", "높음 0", "bandit.txt")])  # fmt: skip


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
         capsys: pytest.CaptureFixture[str]) -> Any:  # fmt: skip
    """시범 프로젝트를 만드는 함수. files 는 릴리스 커밋에 들어갈 파일을 덮어쓴다."""

    def build(files: dict[str, str] | None = None, **options: Any) -> dict[str, Any]:
        """options: outcomes·e2e_outcomes(함수 → fail·skip), fr2_title, imported, release."""
        db = tmp_path / "state" / "factory.db"
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("SF_DB", str(db))
        monkeypatch.setenv("SF_APPROVER", "이품질")
        monkeypatch.setattr(cli, "_now", lambda: NOW)
        root = tmp_path.resolve() / "work" / PKG
        root.mkdir(parents=True)
        world: dict[str, Any] = {
            "root": root, "db": db, "tmp": tmp_path, "home": home.resolve(), "serial": 0,
            "outcomes": options.get("outcomes", {}), "releases": {},
            "e2e_outcomes": options.get("e2e_outcomes", {}),
        }  # fmt: skip
        tree = {"sf.toml": SF_TOML, ".gitignore": ".sf/\n", SERVICES: SERVICES_TEXT,
                "backend/manage.py": "# 백엔드\n", "backend/apps/__init__.py": "",
                "backend/apps/loans/__init__.py": "", UNIT: UNIT_TEXT, API: API_TEXT,
                E2E: E2E_TEXT}  # fmt: skip
        tree.update(
            {
                f"docs/{name}": text
                for name, text in _specs(options.get("fr2_title", "대출 조회")).items()
            }
        )
        tree.update(files or {})
        for rel, text in tree.items():
            _write(root, rel, text)
        _git(root, "init", "-q", "-b", "main")
        _history(world)
        monkeypatch.chdir(root)
        _ingest(world)
        _work_records(world)
        _approvals(world)
        if options.get("release", True):
            _release(world, "0.1.0", imported=options.get("imported", True))
        fake = FakeReleaseTests(world)
        world["tests"] = fake
        monkeypatch.setattr(cli, "make_release_tests", lambda root: fake)
        world["monkeypatch"] = monkeypatch
        capsys.readouterr()
        return world

    return build


def _evidence(*args: str) -> int:
    return cli.main(["evidence", *args])


def _ok(world: dict[str, Any], capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    """--json 으로 만들고 통과(0)를 확인한 뒤 봉투를 돌려준다."""
    code = _evidence("--json", *args)
    out = capsys.readouterr().out
    assert code == 0, out
    envelope: dict[str, Any] = json.loads(out)
    return envelope


def _pack(world: dict[str, Any], capsys: pytest.CaptureFixture[str], *args: str) -> Path:
    return Path(_ok(world, capsys, *args)["data"]["pack_path"])


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _no_pack(world: dict[str, Any], count: int = 0) -> None:
    """evidence/<RUN-ID>/ 도 evidence_pack 행도 늘지 않았다."""
    folder = world["root"] / "evidence"
    assert len(list(folder.glob("*")) if folder.exists() else []) == count
    assert _rows(world, "SELECT count(*) FROM evidence_pack") == [(count,)]


def _records(world: dict[str, Any]) -> list[Path]:
    return sorted((world["root"] / ".sf" / "runs").glob("RUN-*/evidence"))


def _refused(world: dict[str, Any], capsys: pytest.CaptureFixture[str], code: int,
             *args: str) -> str:  # fmt: skip
    got = _evidence(*args)
    out = capsys.readouterr().out
    assert got == code, out
    assert out.splitlines()[-1].startswith("다음: ")
    _no_pack(world)
    return out


# ---------------------------------------------------------------- 성공


def test_evidence_success_creates_pack_files(make: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """T-29, F-10, PRD §7.4, 설계 §2: 첫 묶음의 파일 구성 (이전 릴리스가 없어 diff.json 없음)."""
    world = make()
    pack = _pack(world, capsys)
    assert pack.is_absolute() and pack.parent.resolve() == world["root"] / "evidence"
    present = {p.relative_to(pack).as_posix() for p in pack.rglob("*") if p.is_file()}
    expected = {
        "summary.html", "traceability.xlsx", "traceability.json", "junit/backend.xml",
        "junit/e2e.xml", "junit/backend-output.txt", "junit/coverage.txt", "screenshots/sc01.png",
        "analysis/checks.json", "analysis/backend/ruff.txt", "analysis/backend/bandit.txt",
        "analysis/e2e/pytest.txt", "sbom.cdx.json", "THIRD_PARTY_NOTICES.txt",
        "licenses/Django-5.2.1.txt", "bundle/build-result.json", "bundle/SHA256SUMS.txt",
        "reproduction.yaml", "approvals.json", "agent-log.jsonl", "commits.json", "SHA256SUMS",
    }  # fmt: skip
    assert expected <= present, expected - present
    assert "diff.json" not in present
    assert not any(p.startswith("analysis/build/") for p in present)


def test_evidence_sha256sums_covers_every_other_file(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, AC-10.2: SHA256SUMS 는 자신을 뺀 모든 파일의 실제 해시다."""
    world = make()
    pack = _pack(world, capsys)
    listed = {}
    for line in (pack / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, rel = line.split("  ", 1)
        assert rel not in listed
        listed[rel] = digest
    actual = {p.relative_to(pack).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in pack.rglob("*") if p.is_file() and p != pack / "SHA256SUMS"}  # fmt: skip
    assert listed == actual


def test_evidence_records_pack_row_and_leaves_release_and_runs(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, ERD evidence_pack, BR-20, 설계 §1: 행 하나, release.status 그대로, run 행 없음."""
    world = make()
    runs = _rows(world, "SELECT count(*) FROM run")
    pack = _pack(world, capsys)
    ((release, previous, path, sha, summary),) = _rows(
        world, "SELECT release_id, previous_id, path, sha256, summary_path FROM evidence_pack"
    )
    assert release == "rel-0.1.0" and previous is None
    assert (world["root"] / path).resolve() == pack.resolve()
    assert (world["root"] / summary).resolve() == (pack / "summary.html").resolve()
    assert sha == hashlib.sha256((pack / "SHA256SUMS").read_bytes()).hexdigest()
    assert _rows(world, "SELECT status FROM release") == [("ready",)]
    assert _rows(world, "SELECT count(*) FROM run") == runs


def test_evidence_json_data_matches_cli_schema(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 7-cli-spec §6, 7-cli-schema.json data_evidence: pack_path·sha256·trace·diff_from."""
    world = make()
    envelope = _ok(world, capsys)
    data = envelope["data"]
    assert envelope["command"] == "evidence" and envelope["exit_code"] == 0
    schema = _load(ROOT / "docs" / "7-cli-schema.json")["$defs"]["data_evidence"]
    assert set(data) <= set(schema["properties"])
    assert set(data) == {"pack_path", "sha256", "trace", "diff_from"}
    assert data["trace"] == {"fr": 2, "reached": 2} and data["diff_from"] is None
    sums = Path(data["pack_path"]) / "SHA256SUMS"
    assert data["sha256"] == hashlib.sha256(sums.read_bytes()).hexdigest()
    assert envelope["next"] == (
        f"evidence/{envelope['run_id']}/summary.html 을 검토하고 evidence/ 를 커밋"
    )


def test_evidence_json_envelope_validates_against_schema(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29: 봉투 전체가 docs/7-cli-schema.json 에 맞는다 (jsonschema 가 있을 때)."""
    jsonschema = pytest.importorskip("jsonschema")
    envelope = _ok(make(), capsys)
    jsonschema.validate(envelope, _load(ROOT / "docs" / "7-cli-schema.json"))


def test_evidence_text_output_header_and_last_line(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 7-cli-spec §1: 첫 줄 명령·프로젝트·실행 ID, 마지막 줄은 검토와 커밋 안내."""
    world = make()
    assert _evidence() == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(f"sf evidence · {PKG} · RUN-")
    match = NEXT_RE.match(lines[-1])
    assert match and (world["root"] / "evidence" / match[1] / "summary.html").is_file()


def test_evidence_reruns_tests_on_release_commit_not_head(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §0-1: 시험은 릴리스 커밋을 푼 폴더에서 돈다. 뒤의 커밋·미커밋 변경은 없다."""
    world = make()
    _write(world["root"], "backend/apps/loans/later.py", "# 릴리스 뒤\n")
    _commit(world, "릴리스 뒤 작업")
    _write(world["root"], SERVICES, "# 커밋하지 않은 변경\n")
    pack = _pack(world, capsys)
    (src,) = world["tests"].sources
    assert src[SERVICES] == SERVICES_TEXT
    assert "backend/apps/loans/later.py" not in src and UNIT in src
    assert "릴리스 뒤 작업" not in [c["subject"] for c in _load(pack / "commits.json")]


# ---------------------------------------------------------------- 추적 (AC-10.1)


def _no_us02() -> dict[str, str]:
    return {UNIT: UNIT_TEXT.replace("US-02 목록.", "BR-02 목록.")}


def test_evidence_unreached_fr_is_exit_1_without_pack(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, AC-10.1, 설계 §0-2: FR 에 닿는 시험이 없으면(BR 만 같음) 1, FR 이름을 보인다."""
    world = make(_no_us02())
    runs = _rows(world, "SELECT count(*) FROM run")
    out = _refused(world, capsys, 1)
    assert "FR-02 대출 조회" in out and "FR-01 대출 등록" not in out
    assert _rows(world, "SELECT status FROM release") == [("ready",)]
    assert _rows(world, "SELECT count(*) FROM run") == runs
    (record,) = _records(world)
    assert (record / "traceability.json").is_file()
    assert any(record.rglob("backend-output.txt"))


def test_evidence_unreached_fr_json_still_has_trace(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §1: 추적 끊김(1)이어도 data.trace 가 있다."""
    make(_no_us02())
    assert _evidence("--json") == 1
    assert json.loads(capsys.readouterr().out)["data"]["trace"] == {"fr": 2, "reached": 1}


@pytest.mark.parametrize(
    "files",
    [
        {UNIT: UNIT_TEXT.replace("US-02 목록.", "FR-02 목록.")},
        {UNIT: UNIT_TEXT.replace('"""US-02 목록."""', "pass")
                        .replace("class TestLoanList:", 'class TestLoanList:\n    """US-02."""\n')},
        {UNIT: UNIT_TEXT.replace("US-02 목록.", "목록.")
                        .replace("대출 업무 시험.", "대출 업무 시험. FR-02")},
        {UNIT: UNIT_TEXT.replace("US-02 목록.", "목록.")
                        .replace("FR-01, BR-01", "FR-01~02, BR-01")},
        {UNIT: UNIT_TEXT.replace("US-02 목록.", "목록.")
                        .replace("FR-01, BR-01", "US-01~US-02, BR-01")},
        {UNIT: "# FR-02 목록 시험\n" + UNIT_TEXT.replace("US-02 목록.", "목록.")},
        {UNIT: UNIT_TEXT.replace("US-02 목록.", "목록.")
                        .replace("class TestLoanList:", "# FR-02\nclass TestLoanList:")},
        {UNIT: UNIT_TEXT.replace('"""US-02 목록."""', "# US-02\n        assert True")},
        {UNIT: UNIT_TEXT.replace('"""US-02 목록."""', "pass")
                        .replace("    def test_list", "    # US-02\n    def test_list", 1)},
        {UNIT: UNIT_TEXT.replace('"""US-02 목록."""', 'assert "US-02"')},
    ],
    ids=["direct", "class-docstring", "module-docstring", "fr-range", "us-range",
         "module-top-comment", "class-comment", "body-comment", "function-comment", "body-string"],
)  # fmt: skip
def test_evidence_fr_reached_from_function_class_or_module_text(
    make: Any, capsys: pytest.CaptureFixture[str], files: dict[str, str]
) -> None:
    """T-29, AC-10.1, 설계 §0-2·§4: 함수·클래스·모듈의 글, 직접·US 경유, ID 범위 표기."""
    world = make(files)
    assert _ok(world, capsys)["data"]["trace"] == {"fr": 2, "reached": 2}


@pytest.mark.parametrize(
    "text",
    [
        UNIT_TEXT.replace("US-02 목록.", "목록.")
                 .replace("class TestLoanList:", "# FR-02\n\n\nclass TestLoanList:"),
        UNIT_TEXT.replace("US-02 목록.", "목록.") + "\n\n# FR-02 는 나중에\n",
        UNIT_TEXT.replace("US-02 목록.", "목록.") + '\n\ndef helper():\n    return "FR-02"\n',
    ],
    ids=["detached-class-comment", "trailing-comment", "non-test-function"],
)  # fmt: skip
def test_evidence_detached_text_does_not_reach_fr(
    make: Any, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    """T-29, AC-10.1, 설계 §4: 붙어 있지 않은 주석·시험이 아닌 함수의 글은 적은 곳이 아니다."""
    out = _refused(make({UNIT: text}), capsys, 1)
    assert "FR-02 대출 조회" in out


def test_evidence_fr_reached_through_api_link(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §0-2: FR 로 이어진 API 를 적은 통과 시험으로도 닿는다."""
    files = {UNIT: UNIT_TEXT.replace("FR-01, BR-01", "BR-01"),
             E2E: E2E_TEXT.replace("SC-01, FR-01.", "SC-01.")}  # fmt: skip
    assert _ok(make(files), capsys)["data"]["trace"] == {"fr": 2, "reached": 2}


def test_evidence_fr_with_only_skipped_tests_is_broken(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, AC-10.1, 설계 §0-2: FR 을 적은 시험이 모두 건너뜀이면 끊김이다."""
    world = make(outcomes={"test_list_shows_loans": "skip"})
    out = _refused(world, capsys, 1)
    assert "FR-02 대출 조회" in out and "FR-01 대출 등록" not in out


def test_evidence_fr_with_one_failed_test_is_broken(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, AC-10.1, 설계 §0-2: backend 는 통과해도 FR 을 적은 E2E 시험에 실패가 있으면 끊김."""
    world = make(e2e_outcomes={"test_sc01_register_then_list": "fail"})
    out = _refused(world, capsys, 1)
    assert "FR-01 대출 등록" in out


def test_evidence_backend_test_failure_is_exit_1(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §1: 다시 돌린 backend 시험이 실패하면 1 (FR 을 안 적은 시험이어도)."""
    world = make(outcomes={"test_list_page_size": "fail"})
    _refused(world, capsys, 1)
    (record,) = _records(world)
    assert (record / "traceability.json").is_file()
    assert any(record.rglob("backend-output.txt"))


def test_evidence_br_without_test_is_exit_0_and_unresolved(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §2: BR 에 시험이 없으면 `없음` 이고 종료 0, 미해결 사항에 적는다."""
    pack = _pack(make(), capsys)
    rows = {r["br"]: r for r in _load(pack / "traceability.json")["rows"] if r["br"]}
    assert set(rows) == {"BR-01", "BR-02"}
    assert rows["BR-02"]["verdict"] == "없음" and not rows["BR-02"]["tests"]
    assert rows["BR-01"]["verdict"] == "통과"
    html = (pack / "summary.html").read_text(encoding="utf-8")
    assert "BR-02" in html[html.index("미해결 사항") :]


# ---------------------------------------------------------------- 해시 불일치 (종료 1)


def _flip(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[-2] ^= 1
    path.write_bytes(bytes(data))


@pytest.mark.parametrize(
    "rel",
    ["SHA256SUMS", "sbom.json", "release/THIRD_PARTY_NOTICES.txt",
     "release/licenses/Django-5.2.1.txt"],
)  # fmt: skip
def test_evidence_changed_kit_file_is_exit_1(
    make: Any, capsys: pytest.CaptureFixture[str], rel: str
) -> None:
    """T-29, BR-19, 설계 §1: 빌드 묶음 SHA256SUMS·쓰는 파일이 한 바이트 달라도 1."""
    world = make()
    _flip(world["releases"]["0.1.0"]["kit"] / rel)
    _refused(world, capsys, 1)


@pytest.mark.parametrize("field", ["kit_sha256", "commit", "package_sha256", "bundle"])
def test_evidence_changed_result_copy_is_exit_1(
    make: Any, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    """T-29, BR-19, BR-20: 가져온 build-result 복사본의 kit·commit·package·bundle 해시 ≠ DB."""
    world = make()
    copy = world["releases"]["0.1.0"]["copy"]
    body = _load(copy)
    if field == "bundle":
        sums = f"{'9' * 64}  other.exe\n"
        body["bundle_sums"] = sums
        body["bundle_sha256"] = hashlib.sha256(BOM + sums.encode()).hexdigest()
    else:
        body[field] = "9" * (40 if field == "commit" else 64)
    copy.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    _refused(world, capsys, 1)


def test_evidence_copy_with_altered_bundle_sums_is_refused(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, BR-19: 복사본의 bundle_sums 글만 바꾸면 묶음을 만들지 않는다 (1 또는 형식 3)."""
    world = make()
    copy = world["releases"]["0.1.0"]["copy"]
    body = _load(copy)
    body["bundle_sums"] += f"{'9' * 64}  extra.dll\n"
    copy.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    assert _evidence() in (1, 3)
    _no_pack(world)


# ---------------------------------------------------------------- 사용 오류 (종료 3)


def test_evidence_without_ready_release_is_exit_3(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, BR-19: 빌드 결과를 아직 가져오지 않았으면(ready 없음) 3."""
    world = make(imported=False)
    _refused(world, capsys, 3)
    assert world["tests"].sources == []


def test_evidence_without_any_release_is_exit_3(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29: 릴리스가 하나도 없으면 3."""
    _refused(make(release=False), capsys, 3)


def test_evidence_second_time_is_exit_3_and_shows_path(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, BR-20: 이미 증거 묶음이 있으면 3, 있는 경로를 보인다. 앞 묶음은 그대로."""
    world = make()
    pack = _pack(world, capsys)
    before = (pack / "SHA256SUMS").read_bytes()
    assert _evidence() == 3
    assert pack.name in capsys.readouterr().out
    assert (pack / "SHA256SUMS").read_bytes() == before
    _no_pack(world, count=1)


def test_evidence_spec_changed_in_release_commit_is_exit_3(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, BR-22: 공장 DB 명세가 릴리스 커밋의 docs/ 와 다르면 3, `sf check` 안내."""
    world = make(release=False)
    path = world["root"] / "docs" / "2-PRD.md"
    path.write_text(path.read_text(encoding="utf-8") + "\n덧붙인 글\n", encoding="utf-8")
    _commit(world, "명세를 고침")
    _release(world, "0.1.0")
    capsys.readouterr()
    out = _refused(world, capsys, 3)
    assert "sf check" in out


@pytest.mark.parametrize("missing", ["kit", "copy", "junit"])
def test_evidence_missing_input_is_exit_3(
    make: Any, capsys: pytest.CaptureFixture[str], missing: str
) -> None:
    """T-29, 설계 §1: 빌드 묶음 폴더·build-result 복사본·E2E junit.xml 이 없으면 3."""
    world = make()
    info = world["releases"]["0.1.0"]
    if missing == "kit":
        shutil.rmtree(info["kit"])
    elif missing == "copy":
        info["copy"].unlink()
    else:
        (info["e2e"] / "junit.xml").unlink()
    _refused(world, capsys, 3)


@pytest.mark.parametrize("version", ["9.9.9", "0.1.0"])
def test_evidence_previous_without_pack_is_exit_3(
    make: Any, capsys: pytest.CaptureFixture[str], version: str
) -> None:
    """T-29, AC-10.5: --previous 릴리스가 없거나 증거 묶음이 없으면 3."""
    world = make()
    out = _refused(world, capsys, 3, "--previous", version)
    assert version in out


def _second_release_after_pack(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> Path:
    """0.1.0 의 증거 묶음을 만들고 0.2.0 을 ready 로 만든 뒤, 앞 묶음 폴더를 돌려준다."""
    first = _pack(world, capsys)
    _write(world["root"], "backend/apps/loans/v2.py", "# 0.2.0\n")
    _commit(world, "0.2.0 작업")
    _next_release(world, "0.2.0", 2)
    capsys.readouterr()
    return first


@pytest.mark.parametrize("missing", ["folder", "traceability.json"])
def test_evidence_previous_pack_missing_on_disk_is_exit_3(
    make: Any, capsys: pytest.CaptureFixture[str], missing: str
) -> None:
    """T-29, AC-10.5, 설계 §4: 이전 증거 묶음 폴더·traceability.json 이 없으면 3."""
    world = make()
    first = _second_release_after_pack(world, capsys)
    if missing == "folder":
        shutil.rmtree(first)
    else:
        (first / missing).unlink()
    before = len(list((world["root"] / "evidence").glob("*")))
    assert _evidence() == 3
    assert capsys.readouterr().out.splitlines()[-1].startswith("다음: ")
    assert len(list((world["root"] / "evidence").glob("*"))) == before
    assert _rows(world, "SELECT count(*) FROM evidence_pack") == [(1,)]


@pytest.mark.parametrize("changed", ["SHA256SUMS", "traceability.json"])
def test_evidence_previous_pack_altered_is_exit_1(
    make: Any, capsys: pytest.CaptureFixture[str], changed: str
) -> None:
    """T-29, BR-20, 설계 §4: 이전 묶음의 SHA256SUMS 해시 ≠ DB, traceability.json ≠ 목록이면 1."""
    world = make()
    first = _second_release_after_pack(world, capsys)
    path = first / changed
    path.write_bytes(path.read_bytes() + b"\n")
    assert _evidence() == 1
    assert capsys.readouterr().out.splitlines()[-1].startswith("다음: ")
    _no_pack(world, count=1)


def test_evidence_import_with_previous_is_exit_3(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §4: --import 와 --previous 를 함께 주면 3, 가져오지도 만들지도 않는다."""
    world = make(imported=False)
    path = world["tmp"] / "usb.json"
    path.write_text(json.dumps(world["releases"]["0.1.0"]["result"]), encoding="utf-8")
    _refused(world, capsys, 3, "--import", str(path), "--previous", "0.0.1")
    assert _rows(world, "SELECT count(*) FROM build_result") == [(0,)]


# ---------------------------------------------------------------- 사람·에이전트 커밋 (AC-10.4)


def test_evidence_commits_mark_human_and_agent(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, AC-10.4, 설계 §0-4: 공장 메시지만 agent, 나머지는 human, 병합 커밋 제외."""
    world = make()
    pack = _pack(world, capsys)
    commits = _load(pack / "commits.json")
    kinds = {c["subject"]: c["author_kind"] for c in commits}
    assert kinds == {
        "초기 명세와 뼈대": "human", "#1 테스트 작성": "agent", "#1 구현 (시도 1)": "agent",
        "#T-02 구현 (시도 2)": "agent", "#1 오타를 손으로 고침": "human",
    }  # fmt: skip
    release = world["releases"]["0.1.0"]["commit"]
    assert release in {c["sha"] for c in commits} and all(c["date"] for c in commits)


# ---------------------------------------------------------------- 이전 릴리스와 차이 (AC-10.5)


def _next_release(world: dict[str, Any], version: str, days: int) -> None:
    world["monkeypatch"].setattr(cli, "_now", lambda: NOW + timedelta(days=days))
    _release(world, version, days=days)


def _change_for_v2(world: dict[str, Any]) -> None:
    """BR-01 변경, BR-02 삭제, BR-03 추가, 코드 파일 추가·수정, 시험 추가·삭제·변경."""
    root = world["root"]
    docs = _specs()
    domain = docs["1-domain-definition.md"].replace("v0.1", "v0.2")
    domain = domain.replace("이름이 있다", "이름과 날짜가 있다")
    domain = domain.replace("- **BR-02** 목록은 새 것부터 보인다", "- **BR-03** 연체를 표시한다")
    prd = docs["2-PRD.md"].replace("v0.1", "v0.2").replace("BR-02 를", "BR-03 을")
    unit = UNIT_TEXT[: UNIT_TEXT.index("@pytest")].replace("FR-01, BR-01", "FR-01, BR-01, BR-03")
    unit += 'def test_overdue_is_marked():\n    """BR-03."""\n'
    _write(root, "docs/1-domain-definition.md", domain)
    _write(root, "docs/2-PRD.md", prd)
    _write(root, UNIT, unit)
    _write(root, SERVICES, SERVICES_TEXT + "\n# 날짜 추가\n")
    _write(root, "backend/apps/loans/overdue.py", "# BR-03\n")
    _commit(world, "#1 구현 (시도 2)")
    _ingest(world, NOW + timedelta(days=1))


def test_evidence_second_release_has_diff_from_latest_pack(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, AC-10.5, BR-23, SC-07.5: 바뀐 규칙·코드·시험이 diff.json 에 있다."""
    world = make()
    first = _pack(world, capsys)
    _change_for_v2(world)
    _next_release(world, "0.2.0", 2)
    capsys.readouterr()
    envelope = _ok(world, capsys)
    assert envelope["data"]["diff_from"] == "0.1.0"
    pack = Path(envelope["data"]["pack_path"])
    assert pack != first
    diff = _load(pack / "diff.json")
    assert diff["from"] == "0.1.0" and diff["to"] == "0.2.0"
    items = {k: json.dumps(v, ensure_ascii=False) for k, v in diff["items"].items()}
    assert "BR-03" in items["added"] and "BR-02" in items["removed"]
    assert "BR-01" in items["changed"] and "BR-01" not in items["added"] + items["removed"]
    status = {f["path"]: f["status"] for f in diff["files"]}
    assert "backend/apps/loans/overdue.py" in status and SERVICES in status
    assert status["backend/apps/loans/overdue.py"] != status[SERVICES]
    assert "backend/apps/loans/views.py" not in status
    tests = {k: json.dumps(v, ensure_ascii=False) for k, v in diff["tests"].items()}
    assert "test_overdue_is_marked" in tests["added"]
    assert "test_list_page_size" in tests["removed"]
    assert "test_register_loan_keeps_record" in tests["changed"]
    assert [c["subject"] for c in _load(pack / "commits.json")] == ["#1 구현 (시도 2)"]
    ids = dict(_rows(world, "SELECT release_id, id FROM evidence_pack"))
    assert _rows(world, "SELECT previous_id FROM evidence_pack WHERE release_id = "
                 "'rel-0.2.0'") == [(ids["rel-0.1.0"],)]  # fmt: skip


def test_evidence_removed_fr_does_not_break_next_release(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, AC-10.1, AC-10.5: 문서에서 뺀 FR 은 공장 DB 에 남아 있어도 추적 대상이 아니다."""
    world = make()
    _pack(world, capsys)
    prd = _specs()["2-PRD.md"].replace("v0.1", "v0.2")
    prd = prd.replace("- **FR-02** 대출 조회\n  BR-02 를 지킨다\n", "")
    prd = prd.replace("(관련 FR-02)", "(관련 FR-01)")
    _write(world["root"], "docs/2-PRD.md", prd)
    _write(world["root"], UNIT, UNIT_TEXT.replace("US-02 목록.", "목록."))
    _commit(world, "FR-02 를 뺌")
    _ingest(world, NOW + timedelta(days=1))
    _next_release(world, "0.2.0", 2)
    capsys.readouterr()
    data = _ok(world, capsys)["data"]
    assert data["trace"] == {"fr": 1, "reached": 1}
    diff = _load(Path(data["pack_path"]) / "diff.json")
    assert "FR-02" in json.dumps(diff["items"]["removed"])


@pytest.mark.parametrize(("args", "expected"), [((), "0.2.0"), (("--previous", "0.1.0"), "0.1.0")])
def test_evidence_previous_is_latest_pack_unless_given(
    make: Any, capsys: pytest.CaptureFixture[str], args: tuple[str, ...], expected: str
) -> None:
    """T-29, AC-10.5, 설계 §1: --previous 가 없으면 가장 최근 증거 묶음, 있으면 그 릴리스."""
    world = make()
    _pack(world, capsys)
    for version, days in (("0.2.0", 2), ("0.3.0", 4)):
        _write(world["root"], f"backend/apps/loans/v{days}.py", f"# {version}\n")
        _commit(world, f"{version} 작업")
        _next_release(world, version, days)
        capsys.readouterr()
        if version == "0.2.0":
            _pack(world, capsys)
    data = _ok(world, capsys, *args)["data"]
    assert data["diff_from"] == expected
    assert _load(Path(data["pack_path"]) / "diff.json")["to"] == "0.3.0"


# ---------------------------------------------------------------- 경로 가림


def test_evidence_redacts_project_and_home_paths(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §0-6: 묶음의 글에서 프로젝트 절대 경로는 <project>, 홈 폴더는 ~."""
    world = make()
    pack = _pack(world, capsys)
    for path in pack.rglob("*"):
        if path.is_file() and path.suffix != ".xlsx":
            data = path.read_bytes()
            assert str(world["root"]).encode() not in data, path
            assert str(world["home"]).encode() not in data, path
    output = (pack / "junit" / "backend-output.txt").read_text(encoding="utf-8")
    assert "<project>/backend" in output and "~/.cache/pip" in output
    assert "<project>" in (pack / "analysis" / "backend" / "ruff.txt").read_text(encoding="utf-8")
    assert "<project>" in (pack / "agent-log.jsonl").read_text(encoding="utf-8")
