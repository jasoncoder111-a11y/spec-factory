"""T-22 에이전트 실패 기록·테스트 초안 린트 (구현 전에는 실패해야 한다).

배경(시범 실행 분석): 로컬 9B 모델의 구현 시도가 공장 결함 때문에 실패했다.
(1) 테스트 단계가 커밋한 테스트 파일에 ruff(E501 등)·mypy 오류가 남아도 걸러지지 않았다.
    구현 단계는 테스트를 고칠 수 없어(BR-21, 검사 13) 관문 검사 3·4를 통과할 수 없었다.
(2) OpenCode 가 시간 제한(3600초)에 걸리면 run_in 이 모인 출력을 버리고 TimeoutExpired 만 냈고,
    OpenCodeAgent.run 은 transcript 에 "시간 초과" 한 줄만 남겼다.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from sf.adapters.agent import OpenCodeAgent
from sf.adapters.process import run_in
from sf.adapters.tools import lint_drafts
from sf.cli.run import combine_filters

URL = "http://127.0.0.1:8081"
CHILD = (
    "import sys,time; print('step-1', flush=True); "
    "sys.stderr.write('warn-1\\n'); sys.stderr.flush(); time.sleep(30)"
)


# ---------------------------------------------------------------- A. run_in


def test_run_in_timeout_keeps_partial_output(tmp_path: Path) -> None:
    """T-22: 시간 제한이 지나도 그때까지의 stdout/stderr 를 예외에 담는다."""
    started = time.monotonic()
    try:
        run_in([sys.executable, "-c", CHILD], tmp_path, 1.5)
    except subprocess.TimeoutExpired as exc:
        assert "step-1" in str(exc.output)
        assert "warn-1" in str(exc.stderr)
    else:
        raise AssertionError("TimeoutExpired 가 나야 한다")
    assert time.monotonic() - started < 15


# ---------------------------------------------------------------- B. OpenCodeAgent


def _timeout_agent(output: str | bytes | None, stderr: str | bytes | None) -> OpenCodeAgent:
    def slow(args: list[str], cwd: Path, timeout: float | None) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(args, timeout or 0, output=output, stderr=stderr)

    return OpenCodeAgent(Path("."), "m", URL, slow, lambda u: True)


def test_opencode_timeout_transcript_keeps_partial_output(tmp_path: Path) -> None:
    """T-22: 시간 초과 transcript 에 모인 출력과 시간 초과 줄이 모두 남는다."""
    result = _timeout_agent("partial out", "partial err").run("test", "p", tmp_path / "t.md")
    text = (tmp_path / "t.md").read_text(encoding="utf-8")
    assert "partial out" in text
    assert "partial err" in text
    assert "시간 초과 (3600초)" in text
    assert (result.ok, result.summary) == (False, "시간 초과")


def test_opencode_timeout_handles_none_output(tmp_path: Path) -> None:
    """T-22: output/stderr 가 None 이어도 오류 없이 시간 초과 줄을 남긴다."""
    result = _timeout_agent(None, None).run("test", "p", tmp_path / "t.md")
    assert "시간 초과 (3600초)" in (tmp_path / "t.md").read_text(encoding="utf-8")
    assert (result.ok, result.summary) == (False, "시간 초과")


def test_opencode_timeout_decodes_bytes_output(tmp_path: Path) -> None:
    """T-22: bytes 출력은 utf-8 로 풀어 남긴다."""
    result = _timeout_agent("부분 출력".encode(), b"partial err").run(
        "test", "p", tmp_path / "t.md"
    )
    text = (tmp_path / "t.md").read_text(encoding="utf-8")
    assert "부분 출력" in text
    assert "partial err" in text
    assert "b'" not in text
    assert result.summary == "시간 초과"


# ---------------------------------------------------------------- C. lint_drafts


class Fake:
    """FolderRunner 가짜: 호출을 기록하고 도구별로 정해 둔 결과를 낸다."""

    def __init__(self, **codes: tuple[int, str]) -> None:
        self.calls: list[tuple[list[str], Path]] = []
        self.codes = codes

    def kind(self, args: list[str]) -> str:
        if "mypy" in args:
            return "mypy"
        if "format" in args:
            return "format-check" if "--check" in args else "format"
        if "--fix" in args:
            return "fix"
        return "check"

    def __call__(
        self, args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((args, cwd))
        code, out = self.codes.get(self.kind(args), (0, ""))
        return subprocess.CompletedProcess(args, code, out, "")


FILE = "backend/apps/loans/tests/test_x.py"
REL = "apps/loans/tests/test_x.py"


def test_lint_drafts_runs_tools_in_order_in_backend(tmp_path: Path) -> None:
    """T-22: 포맷 → 자동 수정 → 확인 3종, backend 에서, 경로는 backend 기준."""
    (tmp_path / "backend").mkdir()
    fake = Fake()
    assert lint_drafts(tmp_path, fake)({FILE: "x = 1\n", "docs/readme.md": "# x"}) == ()
    kinds = [fake.kind(args) for args, _ in fake.calls]
    assert kinds[:2] == ["format", "fix"]
    assert sorted(kinds[2:]) == ["check", "format-check", "mypy"]
    for args, cwd in fake.calls:
        assert cwd.resolve() == (tmp_path / "backend").resolve()
        assert REL in args
        assert FILE not in args
        assert not any("readme" in a for a in args)


def test_lint_drafts_reports_lint_and_type_reasons(tmp_path: Path) -> None:
    """T-22: ruff check 1 은 '린트', mypy 1 은 '타입' 사유에 오류 줄을 담는다."""
    (tmp_path / "backend").mkdir()
    fake = Fake(
        check=(1, f"{REL}:3:101: E501 Line too long\n"),
        mypy=(1, f"{REL}:5: error: Incompatible types\n"),
    )
    reasons = lint_drafts(tmp_path, fake)({FILE: "x = 1\n"})
    lint = [r for r in reasons if r.startswith("린트")]
    typ = [r for r in reasons if r.startswith("타입")]
    assert len(reasons) == 2
    assert "E501" in lint[0]
    assert "Incompatible types" in typ[0]


def test_lint_drafts_reports_format_reason_and_caps_lines(tmp_path: Path) -> None:
    """T-22: format --check 1 은 '형식' 사유. 오류 줄은 최대 20줄."""
    (tmp_path / "backend").mkdir()
    many = "".join(f"{REL}:{n}:1: E501 long\n" for n in range(40))
    fake = Fake(**{"format-check": (1, f"Would reformat: {REL}\n")}, check=(1, many))
    reasons = lint_drafts(tmp_path, fake)({FILE: "x = 1\n"})
    assert any(r.startswith("형식") and REL in r for r in reasons)
    lint = next(r for r in reasons if r.startswith("린트"))
    assert lint.count("E501") <= 20


def test_lint_drafts_clean_is_empty(tmp_path: Path) -> None:
    """T-22: 모두 0 으로 끝나면 빈 튜플."""
    (tmp_path / "backend").mkdir()
    assert lint_drafts(tmp_path, Fake())({FILE: "x = 1\n"}) == ()


def test_lint_drafts_without_py_files_calls_nothing(tmp_path: Path) -> None:
    """T-22: .py 가 없으면 명령을 부르지 않는다."""
    (tmp_path / "backend").mkdir()
    fake = Fake()
    assert lint_drafts(tmp_path, fake)({"backend/README.md": "# x", "a.json": "{}"}) == ()
    assert fake.calls == []


def test_lint_drafts_real_ruff_fixes_imports_and_reports_e501(tmp_path: Path) -> None:
    """T-22: 실제 ruff 로 import 순서는 자동 수정, 줄 길이는 '린트' 사유로 남는다."""
    backend = tmp_path / "backend"
    tests = backend / "apps" / "loans" / "tests"
    tests.mkdir(parents=True)
    (backend / "pyproject.toml").write_text(
        '[tool.ruff]\nline-length = 100\n\n[tool.ruff.lint]\nselect = ["E", "F", "I"]\n',
        encoding="utf-8",
    )
    long_line = "xxxx " * 22  # ruff 는 공백 없는 한 단어 줄을 E501 에서 뺀다
    long = f'"""{long_line}"""\n\n\ndef test_a() -> None:\n    assert True\n'
    unsorted = "import sys\nimport os\n\n\ndef test_b() -> None:\n    assert os and sys\n"
    (tests / "test_long.py").write_text(long, encoding="utf-8")
    (tests / "test_order.py").write_text(unsorted, encoding="utf-8")
    drafts = {
        "backend/apps/loans/tests/test_long.py": long,
        "backend/apps/loans/tests/test_order.py": unsorted,
    }
    reasons = lint_drafts(tmp_path, run_in)(drafts)
    assert (tests / "test_order.py").read_text(encoding="utf-8") != unsorted
    lint = [r for r in reasons if r.startswith("린트")]
    assert lint
    assert "E501" in lint[0]
    assert "test_long.py" in lint[0]
    assert "test_order.py" not in lint[0]


# ---------------------------------------------------------------- D. combine_filters


def test_combine_filters_concatenates_reasons_and_calls_all() -> None:
    """T-22: 모든 필터를 부르고 사유를 이어 붙인다."""
    seen: list[str] = []

    def first(files: object) -> tuple[str, ...]:
        seen.append("a")
        return ("a1", "a2")

    def second(files: object) -> tuple[str, ...]:
        seen.append("b")
        return ("b1",)

    combined = combine_filters(first, second)
    assert combined({"x.py": ""}) == ("a1", "a2", "b1")
    assert seen == ["a", "b"]
    assert combine_filters()({"x.py": ""}) == ()
