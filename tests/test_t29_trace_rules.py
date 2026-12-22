"""T-29 추적 규칙과 시험 실행 어댑터 (F-10, AC-10.1). 시범 리허설에서 정한 규칙을 고정한다."""

from __future__ import annotations

import subprocess
from pathlib import Path

from sf.adapters.release_tests import BackendReleaseTests
from sf.release.trace import TraceItem, build_trace, code_locations, junit_cases, refs_in, test_refs

MODULE = "backend/apps/loans/tests/test_x.py"
SOURCE = '''"""BR-01~BR-09, FR-01~03."""


class RuleTests:
    """BR-02, US-05."""

    def test_named(self):
        """BR-04."""

    def test_plain(self):
        pass


# API-07
def test_top():
    pass
'''


def test_nearest_text_wins_per_kind() -> None:
    """T-29, AC-10.1: 머리글의 넓은 범위는 더 가까운 글에 같은 종류가 없을 때만 붙는다."""
    refs = test_refs({MODULE: SOURCE})
    name = "apps.loans.tests.test_x"
    requirements = {"FR-01", "FR-02", "FR-03"}
    assert refs[f"{name}.RuleTests.test_named"] == {"BR-04", "US-05"} | requirements
    assert refs[f"{name}.RuleTests.test_plain"] == {"BR-02", "US-05"} | requirements
    top = refs[f"{name}.test_top"]
    assert "API-07" in top and {f"BR-0{n}" for n in range(1, 10)} <= top


def test_refs_in_ignores_lookalikes() -> None:
    """T-29: NFR-15·API-C01·T-01 은 추적 ID 가 아니고, 거꾸로 된 범위는 펼치지 않는다."""
    assert refs_in("NFR-15 API-C01 T-01 SC-05.7") == {"SC-05"}
    assert refs_in("US-04~US-02") == {"US-04"}


def test_only_br_match_does_not_reach_requirement() -> None:
    """T-29, AC-10.1: BR 만 적은 시험은 FR 에 닿은 것이 아니다."""
    items = [TraceItem("FR-01", "FR", "등록", "h"), TraceItem("BR-01", "BR", "규칙", "h")]
    junit = '<testsuite><testcase classname="t" name="test_a"/></testsuite>'
    cases = junit_cases("backend", junit, {"t.test_a": {"BR-01"}})
    trace = build_trace(items, [("FR-01", "BR-01")], cases, {})
    assert [i.key for i in trace.unreached] == ["FR-01"]
    assert [(r.br, r.verdict) for r in trace.rows] == [("", "없음"), ("BR-01", "통과")]


def test_code_location_prefers_function_over_file_header() -> None:
    """T-29, WF-F09: 함수에 적은 ID 는 `파일:줄 이름`, 파일 머리글만 있으면 `파일:줄`."""
    text = '"""BR-01, BR-02."""\n\n\ndef save():\n    """BR-01."""\n'
    found = code_locations({"backend/a.py": text, "frontend/b.html": "<p>\n{# WF-01 #}"})
    assert found["BR-01"] == ("backend/a.py:4 save",)
    assert found["BR-02"] == ("backend/a.py:1",)
    assert found["WF-01"] == ("frontend/b.html:2",)


def test_release_tests_run_in_exported_source(tmp_path: Path) -> None:
    """T-29, F-10: 시험은 작업 폴더가 아니라 커밋을 푼 폴더에서 돌고 JUnit·커버리지를 남긴다."""
    calls: list[tuple[list[str], Path]] = []

    def runner(args: list[str], cwd: Path, _timeout: float | None
               ) -> subprocess.CompletedProcess[str]:  # fmt: skip
        calls.append((args, cwd))
        out = "TOTAL  10  1  90%\n" if args[-1] == "report" else "pytest 8.0\n"
        return subprocess.CompletedProcess(args, 0, out, "")

    src, out = tmp_path / "src", tmp_path / "out"
    out.mkdir()
    run = BackendReleaseTests(tmp_path / "project", runner).run(src, out)
    assert (run.exit_code, run.coverage) == (0, 90.0)
    assert calls[0][1] == src / "backend"
    assert f"--junitxml={(out / 'backend.xml').resolve()}" in calls[0][0]
    assert (out / "coverage.txt").read_text(encoding="utf-8").startswith("TOTAL")
