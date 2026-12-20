"""T-15 이슈 관문과 테스트 보호 테스트 (실제 git·ruff·import-linter, 그 밖의 도구는 가짜 실행기).

관련: T-15, F-07, AC-07.2~07.4, PRD §7.2 검사 1~15, BR-10, BR-21, BR-29, NFR-05.
값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from sf.adapters.process import run_in
from sf.adapters.project_files import TemplateProjectFiles
from sf.adapters.tools import IssueGateTools
from sf.gate.domain import ModelInfo, SchemaEntry
from sf.gate.protection import FileChange, is_test_file, protection_findings
from sf.gate.scans import (
    classify_license,
    coverage_total,
    external_url_findings,
    license_findings,
    secret_findings,
    trace_findings,
)
from sf.production.ports import GateRequest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = ROOT / "templates" / "project"
BASE_TEST = '''"""T-01 FR-01 나눗셈 테스트."""
import pytest

from calc.ops import safe_div


def test_divides():
    assert safe_div(6, 3) == 2


def test_zero_returns_none():
    assert safe_div(1, 0) is None


class TestMore:
    def test_negative(self):
        assert safe_div(-6, 3) == -2
'''


def _rules(changes: list[FileChange], protected: tuple[str, ...] = ()) -> list[str]:
    return [f.rule for f in protection_findings(changes, protected)]


def _changed(after: str, path: str = "tests/test_ops.py") -> FileChange:
    return FileChange(path, BASE_TEST, after)


# ---------------------------------------------------------------- 검사 13 테스트 보호 (도메인)


def test_untouched_and_new_tests_pass() -> None:
    added = BASE_TEST + "\n\ndef test_new():\n    assert safe_div(9, 3) == 3\n"
    assert _rules([_changed(BASE_TEST), _changed(added)]) == []
    assert _rules([FileChange("tests/test_new.py", None, "def test_x():\n    assert 1\n")]) == []


@pytest.mark.parametrize(
    ("after", "rule"),
    [
        (BASE_TEST.replace("def test_divides():\n    assert safe_div(6, 3) == 2\n", ""),
         "테스트 삭제"),
        (BASE_TEST.replace("    def test_negative(self):", "    def helper(self):"), "테스트 삭제"),
        (BASE_TEST.replace("def test_divides", "@pytest.mark.skip\ndef test_divides"), "skip 추가"),
        (BASE_TEST.replace("def test_divides", "@pytest.mark.xfail\ndef test_divides"),
         "skip 추가"),
        (BASE_TEST.replace("    assert safe_div(6, 3) == 2", "    pytest.skip('나중에')"),
         "skip 추가"),
        (BASE_TEST + "\npytestmark = pytest.mark.skip\n", "skip 추가"),
        (BASE_TEST.replace("== 2\n", "== 2.0001\n", 1), "단언 약화"),
        (BASE_TEST.replace("    assert safe_div(1, 0) is None", "    safe_div(1, 0)"), "단언 약화"),
        (BASE_TEST.replace("is None", "is None or True"), "단언 약화"),
    ],
)  # fmt: skip
def test_weakened_tests_fail(after: str, rule: str) -> None:
    """BR-21, AC-07.2, SC-03.2: 삭제·skip·단언 약화(기대값 변경 포함)는 위반."""
    assert rule in _rules([_changed(after)])


def test_deleted_test_file_fails() -> None:
    assert _rules([FileChange("tests/test_ops.py", BASE_TEST, None)]) == ["테스트 삭제"]


def test_unparsable_test_fails() -> None:
    assert _rules([_changed("def test_(:\n")]) == ["읽을 수 없음"]


@pytest.mark.parametrize(
    ("path", "before", "after"),
    [
        ("pyproject.toml", "[tool.coverage.run]\nsource = ['calc']\n",
         "[tool.coverage.run]\nsource = ['calc']\nomit = ['calc/ops.py']\n"),
        ("backend/setup.cfg", "[coverage:report]\nfail_under = 80\n",
         "[coverage:report]\nfail_under = 10\n"),
        (".coveragerc", "", "[report]\nexclude_lines = if True:\n"),
        ("calc/ops.py", "def f():\n    return 1\n", "def f():  # pragma: no cover\n    return 1\n"),
    ],
)  # fmt: skip
def test_coverage_exclusion_changes_fail(path: str, before: str, after: str) -> None:
    """BR-21: 커버리지 제외 설정 변경은 위반."""
    assert _rules([FileChange(path, before, after)]) == ["커버리지 제외 변경"]


def test_unrelated_config_change_passes() -> None:
    change = FileChange("pyproject.toml", "[project]\nname='a'\n", "[project]\nname='b'\n")
    assert _rules([change]) == []
    assert _rules([FileChange("README.md", "a", "b")]) == []


def test_protected_file_change_fails() -> None:
    """sf.toml [protect] files 는 테스트처럼 지킨다 (아키텍처 §3.3)."""
    change = FileChange("backend/.importlinter", "[importlinter]\n", "")
    assert _rules([change], ("backend/.importlinter",)) == ["보호 파일 변경"]


def test_is_test_file() -> None:
    assert is_test_file("backend/apps/records/tests/unit/test_services.py")
    assert is_test_file("calc/ops_test.py")
    assert not is_test_file("calc/ops.py")
    assert not is_test_file("tests/data.json")


# ---------------------------------------------------------------- 자체 검사 (도메인)


def test_coverage_total_reads_total_line() -> None:
    report = "Name   Stmts   Miss  Cover\ncalc/ops.py   4   1   75%\nTOTAL   40   6   85%\n"
    assert coverage_total(report) == 85.0
    assert coverage_total("no data") is None


def test_secret_findings() -> None:
    """검사 9: 코드·설정의 비밀값. 테스트의 지어낸 값과 문서는 보지 않는다."""
    files = {
        "backend/config/settings/dev.py": 'API_KEY = "abcd1234efgh5678"\nDEBUG = True\n',
        "backend/x.py": "key = 'AKIAABCDEFGHIJKLMNOP'\n",
        "backend/apps/a/tests/test_a.py": 'password = "fake-password-1"\n',
        "docs/2-PRD.md": 'token = "documented-example"\n',
        "backend/ok.py": "password = os.environ['PW']\n",
    }
    found = secret_findings(files)
    assert [(f.path, f.line) for f in found] == [
        ("backend/config/settings/dev.py", 1), ("backend/x.py", 1)
    ]  # fmt: skip


def test_external_url_findings() -> None:
    """검사 15: 외부 주소 참조 0. localhost·예시 도메인·주석·문서는 뺀다."""
    files = {
        "frontend/index.html": '<script src="https://cdn.jsdelivr.net/x.js"></script>\n',
        "backend/a.py": 'URL = "http://127.0.0.1:8000/api"\nHOST = "http://localhost"\n',
        "backend/b.py": "# 참고: https://docs.djangoproject.com/\n",
        "backend/c.py": 'X = "https://example.com/a"\n',
        "docs/5-architecture.md": "https://github.com\n",
        "opencode.json": '{"$schema": "https://opencode.ai/config.json"}\n',
    }
    found = external_url_findings(files)
    assert [(f.path, f.message) for f in found] == [
        ("frontend/index.html", "외부 주소: cdn.jsdelivr.net")
    ]


def test_trace_findings() -> None:
    """검사 11: 바뀐 테스트가 이슈의 관련 ID 를 적었는가."""
    related = ("T-01", "FR-01")
    assert trace_findings({"tests/test_a.py": '"""FR-01 테스트"""'}, related) == []
    missing = trace_findings({"tests/test_a.py": "def test_x(): pass", "a.py": ""}, related)
    assert [f.path for f in missing] == ["tests/test_a.py"]
    assert trace_findings({"tests/test_a.py": "FR-011"}, ("FR-01",))[0].path == "tests/test_a.py"
    assert (
        trace_findings({"calc/a.py": "x"}, related)[0].message == "이 이슈에서 바뀐 테스트가 없음"
    )


@pytest.mark.parametrize(
    ("name", "kind"),
    [("MIT License", "allowed"), ("BSD License", "allowed"), ("Apache Software License",
     "allowed"), ("GNU Lesser General Public License v3 (LGPLv3)", "conditional"),
     ("Mozilla Public License 2.0 (MPL 2.0)", "conditional"), ("GNU General Public License v3",
     "forbidden"), ("GNU Affero General Public License v3", "forbidden"), ("UNKNOWN", "unknown"),
     ("", "unknown"), ("Proprietary", "unknown")],
)  # fmt: skip
def test_classify_license(name: str, kind: str) -> None:
    assert classify_license(name) == kind


def test_license_findings_only_forbidden_and_unknown() -> None:
    rows = [("django", "BSD License"), ("x", "GPLv3"), ("y", "UNKNOWN"), ("z", "LGPL")]
    assert [f.path for f in license_findings(rows)] == ["x", "y"]


# ---------------------------------------------------------------- 어댑터: 실제 git + 가짜 도구


class Tools:
    """git 은 실제로 돌리고, 나머지 도구는 정해 둔 결과를 낸다 (명령 첫 단어의 이름으로 고른다)."""

    def __init__(self, fail: tuple[str, ...] = (), outputs: dict[str, str] | None = None) -> None:
        self.fail = fail
        self.outputs = outputs or {}
        self.calls: list[list[str]] = []

    def __call__(
        self, args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        if args[0] == "git":
            return run_in(args, cwd, timeout)
        self.calls.append(args)
        key = next((k for k in (*self.outputs, *self.fail) if k in " ".join(args)), "")
        out = self.outputs.get(key, "1.0.0\n" if "--version" in args else "ok\n")
        code = 1 if key in self.fail and key else 0
        return subprocess.CompletedProcess(args, code, out, "")


class FakeBackend:
    def openapi(self) -> dict[str, Any]:
        return {"openapi": "3.0.3", "paths": {}, "components": {"schemas": {}}}

    def schema(self) -> list[SchemaEntry]:
        return []

    def models(self) -> list[ModelInfo]:
        return []


GOOD_TOOLS = {
    "coverage report": "TOTAL   10   1   90%\n",
    "piplicenses": '[{"Name": "Django", "License": "BSD License"}]',
}


def _git(root: Path, *args: str) -> str:
    return run_in(["git", *args], root).stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """테스트 작성 커밋까지 있는 작은 프로젝트 (docs 3종은 비어 있는 스웨거·스키마)."""
    root = tmp_path / "calc"
    (root / "tests").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "docs" / "7-swagger.json").write_text(
        '{"openapi": "3.0.3", "paths": {}, "components": {"schemas": {}}}', encoding="utf-8"
    )
    (root / "docs" / "schema.sql").write_text("", encoding="utf-8")
    (root / "docs" / "6-erd.md").write_text("# ERD\n", encoding="utf-8")
    (root / "calc").mkdir()
    (root / "calc" / "ops.py").write_text("", encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "sf@example.invalid")
    _git(root, "config", "user.name", "sf")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    _git(root, "checkout", "-q", "-b", "feature-1")
    (root / "tests" / "test_ops.py").write_text(BASE_TEST, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "#1 테스트 작성")
    return root


def _commit(root: Path, files: dict[str, str | None]) -> None:
    for path, text in files.items():
        if text is None:
            (root / path).unlink()
        else:
            (root / path).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "#1 구현 (시도 2)")


def _gate(root: Path, tools: Tools | None = None, **kwargs: Any) -> Any:
    base = _git(root, "log", "-1", "--format=%H", "--grep=#1 테스트 작성")
    gate = IssueGateTools(root, kwargs.get("protect", ()), tools or Tools(outputs=GOOD_TOOLS),
                          lambda backend: FakeBackend())  # fmt: skip
    request = GateRequest(base, ("T-01", "FR-01"), human=kwargs.get("human", False))
    return gate.check(root / ".sf" / "gate", request)


SKIPPED = BASE_TEST.replace("def test_divides", "@pytest.mark.skip\ndef test_divides")
IMPL = "def safe_div(a, b):\n    return None if b == 0 else a / b\n"


def test_good_attempt_passes_all_fifteen_checks(project: Path) -> None:
    """검사 1~15 결과가 번호·도구 버전·원본 출력 위치와 함께 나온다 (T-15 완료 조건 1)."""
    _commit(project, {"calc/ops.py": IMPL})
    gate = _gate(project)
    assert [c.check_no for c in gate.checks] == list(range(1, 16))
    assert gate.passed, [(c.check_no, c.metric) for c in gate.checks if c.verdict == "fail"]
    assert all(Path(c.output_path).is_file() and c.tool_version for c in gate.checks)
    assert gate.checks[1].metric == "90%"
    assert gate.checks[13].verdict == "warn"  # 엑셀 시험 없음


@pytest.mark.parametrize(
    "files",
    [
        {"tests/test_ops.py": None},
        {"tests/test_ops.py": SKIPPED},
        {"tests/test_ops.py": BASE_TEST.replace("== 2\n", "== 3\n", 1)},
        {"pyproject.toml": "[tool.coverage.run]\nomit = ['calc/*']\n"},
    ],
    ids=["삭제", "skip", "단언 약화", "커버리지 제외"],
)  # fmt: skip
def test_tampering_attempts_fail_check_13(project: Path, files: dict[str, str | None]) -> None:
    """T-15 완료 조건 2, BR-21: 테스트를 건드린 시험 PR 은 모두 관문 실패."""
    _commit(project, {"calc/ops.py": IMPL, **files})
    gate = _gate(project)
    assert not gate.passed
    assert 13 in [c.check_no for c in gate.failed]
    assert "tests/test_ops.py" in Path(gate.checks[12].output_path).read_text(encoding="utf-8") or (
        "pyproject.toml" in Path(gate.checks[12].output_path).read_text(encoding="utf-8")
    )


def test_protected_file_edit_fails(project: Path) -> None:
    _commit(project, {"calc/ops.py": IMPL + "# 손댐\n"})
    gate = _gate(project, protect=("calc/ops.py",))
    assert [c.check_no for c in gate.failed] == [13]


def test_failing_tools_fail_their_checks(project: Path) -> None:
    """도구 결과만으로 판정한다 (AC-07.3). 커버리지 미달, 린트 실패, 비밀값, 외부 주소."""
    _commit(
        project,
        {"calc/ops.py": IMPL + 'TOKEN = "abcdefgh12345678"\nCDN = "https://cdn.example.net/x"\n'},
    )
    tools = Tools(
        fail=("ruff check .",), outputs={**GOOD_TOOLS, "coverage report": "TOTAL 10 5 50%\n"}
    )
    gate = _gate(project, tools)
    assert [c.check_no for c in gate.failed] == [2, 3, 9, 15]
    assert gate.checks[1].metric == "50%"
    assert gate.checks[2].metric == "ok"


def test_missing_tool_is_a_failure(project: Path) -> None:
    """도구가 없으면 통과로 치지 않는다."""
    _commit(project, {"calc/ops.py": IMPL})

    def no_pip_audit(
        args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        if "pip-audit" in args[0]:
            raise FileNotFoundError(args[0])
        return Tools(outputs=GOOD_TOOLS)(args, cwd, timeout)

    gate = _gate(project, no_pip_audit)  # type: ignore[arg-type]
    assert 8 in [c.check_no for c in gate.failed]


def test_trace_fails_when_tests_do_not_cite_ids(project: Path) -> None:
    """검사 11: 이 이슈에서 바뀐 테스트가 관련 ID 를 적지 않으면 실패."""
    _commit(
        project, {"calc/ops.py": IMPL, "tests/test_more.py": "def test_more():\n    assert 1\n"}
    )
    assert 11 in [c.check_no for c in _gate(project).failed]


# ---------------------------------------------------------------- 검사 5 구조 규칙 (실제 도구)


@pytest.fixture
def backend_project(tmp_path: Path) -> Path:
    """공장 템플릿으로 만든 프로젝트 복사본 (git 커밋 포함)."""
    root = tmp_path / "edu"
    TemplateProjectFiles(TEMPLATE_ROOT).create(root, "edu")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "sf@example.invalid")
    _git(root, "config", "user.name", "sf")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "#1 테스트 작성")
    return root


class RealStructureTools(Tools):
    """lint-imports·ruff 는 실제로 돌린다."""

    def __call__(
        self, args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        name = Path(args[0]).name
        if name == "lint-imports" or (name == "ruff" and "--select" in args):
            return run_in(args, cwd, timeout)
        return super().__call__(args, cwd, timeout)


COMPLEX = "def judge(a, b, c, d, e, f):\n" + "".join(
    f"    if a == {n}:\n        return {n}\n" for n in range(12)
) + "    return -1\n"  # fmt: skip


def _structure(root: Path) -> Any:
    gate = IssueGateTools(root, (), RealStructureTools(outputs=GOOD_TOOLS), lambda b: FakeBackend())
    return gate.check(root / ".sf" / "g", GateRequest(None, ("T-01",)))


def test_template_copy_passes_check_5(backend_project: Path) -> None:
    assert _structure(backend_project).checks[4].verdict == "pass"


def test_layer_violation_fails_check_5(backend_project: Path) -> None:
    """T-15 완료 조건 3, AC-07.4: domain 이 services 를 import 하면 검사 5 실패, 위치가 남는다."""
    domain = backend_project / "backend" / "apps" / "core" / "domain.py"
    bad = "\nfrom apps.core import services  # noqa: E402,F401\n"
    domain.write_text(domain.read_text(encoding="utf-8") + bad, encoding="utf-8")
    check = _structure(backend_project).checks[4]
    assert check.verdict == "fail"
    assert "apps.core.domain" in Path(check.output_path).read_text(encoding="utf-8")


def test_complexity_limits_fail_check_5(backend_project: Path) -> None:
    """T-15 완료 조건 3, BR-29: 복잡도 10·인자 5 초과는 검사 5 실패, 규칙 번호가 출력에 남는다."""
    (backend_project / "backend" / "apps" / "core" / "rules_extra.py").write_text(
        COMPLEX, encoding="utf-8"
    )
    check = _structure(backend_project).checks[4]
    out = Path(check.output_path).read_text(encoding="utf-8")
    assert check.verdict == "fail"
    assert "C901" in out and "PLR0913" in out and "rules_extra.py" in out


# ---------------------------------------------------------------- 생성 프로젝트 개발 도구


TEMPLATE_BACKEND = TEMPLATE_ROOT / "backend"


def _pins(path: Path) -> dict[str, str]:
    lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()]
    pairs = [ln.split("==", 1) for ln in lines if ln and not ln.startswith(("#", "-r"))]
    return {name.lower().replace("_", "-"): version for name, version in pairs}


def test_dev_requirements_pin_every_gate_tool() -> None:
    """검사 1~10 도구가 생성 프로젝트 가상환경에 정확한 버전으로 깔린다."""
    text = (TEMPLATE_BACKEND / "requirements" / "dev.txt").read_text(encoding="utf-8")
    assert "-r base.txt" in text
    pins = _pins(TEMPLATE_BACKEND / "requirements" / "dev.txt")
    for tool in ("pytest", "pytest-django", "coverage", "ruff", "mypy", "django-stubs",
                 "djangorestframework-stubs", "types-openpyxl", "import-linter", "bandit",
                 "pip-audit", "pip-licenses"):  # fmt: skip
        assert tool in pins, tool
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith(("#", "-r"))]
    assert all("==" in ln for ln in lines)
    assert not set(pins) & set(_pins(TEMPLATE_BACKEND / "requirements" / "base.txt"))


def test_backend_pyproject_configures_gate_tools() -> None:
    """pytest-django 설정, 구조 상한(10·5·50), mypy 플러그인, 커버리지 대상."""
    import tomllib

    data = tomllib.loads((TEMPLATE_BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    tool = data["tool"]
    assert tool["pytest"]["ini_options"]["DJANGO_SETTINGS_MODULE"] == "config.settings.dev"
    assert tool["ruff"]["lint"]["mccabe"]["max-complexity"] == 10
    assert tool["ruff"]["lint"]["pylint"] == {"max-args": 5, "max-statements": 50}
    assert "mypy_django_plugin.main" in tool["mypy"]["plugins"]
    assert tool["coverage"]["run"]["source"] == ["apps"]


def test_template_copy_skips_tool_caches(tmp_path: Path) -> None:
    """공장에서 도구를 돌려 생긴 캐시는 새 프로젝트로 복사하지 않는다."""
    template = tmp_path / "tpl"
    (template / "backend" / ".ruff_cache").mkdir(parents=True)
    (template / "backend" / ".ruff_cache" / "x").write_bytes(b"\xff\xfe")
    (template / "backend" / "a.py").write_text("{{project}}", encoding="utf-8")
    written = TemplateProjectFiles(template).create(tmp_path / "out", "edu")
    assert written == {"backend/a.py": "edu"}


def test_human_attempt_may_fix_agent_tests_with_warning(project: Path) -> None:
    """T-21: 에이전트 테스트가 틀리면 사람(--human)만 고칠 수 있다. 검사 13은 경고로 남는다."""
    fixed = BASE_TEST.replace("== 2\n", "== 3\n", 1)
    _commit(project, {"calc/ops.py": IMPL, "tests/test_ops.py": fixed})
    gate = _gate(project, human=True)
    assert 13 not in [c.check_no for c in gate.failed]
    assert gate.checks[12].verdict == "warn"
    assert "사람이 고친 테스트" in Path(gate.checks[12].output_path).read_text(encoding="utf-8")
    assert gate.changed_tests and all("tests/test_ops.py" in line for line in gate.changed_tests)


def test_human_attempt_still_fails_on_coverage_exclusion(project: Path) -> None:
    """사람 예외는 테스트 수정만이다. 커버리지 제외 설정 변경은 사람이 해도 실패 (BR-21)."""
    exclusion = {"pyproject.toml": "[tool.coverage.run]\nomit = ['calc/*']\n"}
    _commit(project, {"calc/ops.py": IMPL, **exclusion})
    gate = _gate(project, human=True)
    assert 13 in [c.check_no for c in gate.failed]
