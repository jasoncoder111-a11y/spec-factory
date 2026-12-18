"""T-19 Opengrep 자체 규칙 세트 테스트 (기획서 D-09, PRD §7.2 검사 7).

규칙마다 시험 코드가 있고(`# ruleid:` 걸려야 함, `# ok:` 걸리면 안 됨)
`opengrep scan --test` 로 돈다.
실제 도구 시험은 opengrep 이 없으면 건너뛴다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from sf.adapters.process import run_in
from sf.adapters.project_files import TemplateProjectFiles
from sf.adapters.tools import OPENGREP_RULES, IssueGateTools

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "rules" / "opengrep"
OPENGREP = shutil.which("opengrep")
needs_opengrep = pytest.mark.skipif(OPENGREP is None, reason="opengrep 이 설치되어 있지 않다")


def _rule_files() -> list[Path]:
    return sorted(RULES.glob("*.yaml"))


def test_gate_uses_repository_rules() -> None:
    assert OPENGREP_RULES == RULES


def test_rule_set_covers_django_owasp_topics() -> None:
    """D-09: 원시 SQL·CSRF·XSS·역직렬화·명령 실행·수식(BR-27)·외부 연결(BR-24)·설정."""
    ids = {path.stem for path in _rule_files()}
    assert ids == {
        "sf-raw-sql", "sf-csrf-exempt", "sf-mark-safe", "sf-unsafe-deserialization",
        "sf-code-exec", "sf-excel-formula-values", "sf-outbound-http", "sf-insecure-settings",
    }  # fmt: skip


@pytest.mark.parametrize("path", _rule_files(), ids=lambda p: p.stem)
def test_every_rule_has_test_code(path: Path) -> None:
    """규칙마다 같은 이름의 시험 파일에 걸려야 할 줄과 걸리면 안 될 줄이 모두 있다."""
    text = path.read_text(encoding="utf-8")
    assert re.findall(r"^  - id: (\S+)$", text, re.M) == [path.stem]
    assert re.search(r"^    severity: ERROR$", text, re.M)
    assert re.search(r"^    message: \S", text, re.M)
    test_code = (RULES / f"{path.stem}.py").read_text(encoding="utf-8")
    assert f"# ruleid: {path.stem}" in test_code
    assert f"# ok: {path.stem}" in test_code


@needs_opengrep
def test_opengrep_rule_tests_pass() -> None:
    result = subprocess.run(  # noqa: S603
        [str(OPENGREP), "scan", "--test", str(RULES)],
        capture_output=True, text=True, timeout=300, check=False,
    )  # fmt: skip
    out = result.stdout + result.stderr
    assert f"{len(_rule_files())}/{len(_rule_files())}: ✓ All tests passed" in out, out


@needs_opengrep
def test_opengrep_rule_tests_catch_a_wrong_expectation(tmp_path: Path) -> None:
    """시험이 실제로 판정한다: 걸려야 할 줄을 ok 로 바꾸면 실패한다."""
    copy = tmp_path / "rules"
    shutil.copytree(RULES, copy)
    test_code = copy / "sf-mark-safe.py"
    text = test_code.read_text(encoding="utf-8")
    test_code.write_text(text.replace("# ruleid: sf-mark-safe", "# ok: sf-mark-safe", 1), "utf-8")
    result = subprocess.run(  # noqa: S603
        [str(OPENGREP), "scan", "--test", str(copy)],
        capture_output=True, text=True, timeout=300, check=False,
    )  # fmt: skip
    assert "✖ sf-mark-safe" in result.stdout + result.stderr


@pytest.fixture
def backend_copy(tmp_path: Path) -> Path:
    root = tmp_path / "edu"
    TemplateProjectFiles(ROOT / "templates" / "project").create(root, "edu")
    run_in(["git", "init", "-q", "-b", "main"], root)
    return root


def _check_7(root: Path) -> tuple[str, str]:
    gate = IssueGateTools(root, (), run_in, lambda backend: None)  # type: ignore[arg-type,return-value]
    check = gate.run_checks(root / ".sf" / "g", (7,))[0]
    return check.verdict, Path(check.output_path).read_text(encoding="utf-8")


@needs_opengrep
def test_template_passes_check_7(backend_copy: Path) -> None:
    verdict, output = _check_7(backend_copy)
    assert verdict == "pass", output


@needs_opengrep
def test_unsafe_code_fails_check_7(backend_copy: Path) -> None:
    """검사 7: 자체 규칙 위반(mark_safe)은 실패하고 규칙 ID·위치가 출력에 남는다."""
    bad = backend_copy / "backend" / "apps" / "core" / "unsafe_view.py"
    bad.write_text(
        "from django.utils.safestring import mark_safe\n\n\n"
        "def banner(name: str) -> str:\n    return mark_safe('<b>' + name + '</b>')\n",
        encoding="utf-8",
    )
    verdict, output = _check_7(backend_copy)
    assert verdict == "fail"
    assert "sf-mark-safe" in output and "unsafe_view.py" in output
