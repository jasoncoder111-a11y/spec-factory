"""T-29 `sf gate e2e` 어댑터가 실행 기록 폴더에 junit.xml 을 남긴다.

관련: T-29, F-10, AC-10.1, PRD §7.4. 설계: sf-pilot/t29-design.md §0-1·§4.
구현 없이 먼저 작성한 테스트다. 픽스처는 T-23 테스트의 것을 쓴다.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from xml.etree import ElementTree

from sf.adapters.e2e_gate import E2EGateTools
from tests.test_t23_e2e_gate import RUN_DIR, FakeRunner, _tools, make_project


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "edu-record"
    root.mkdir()
    return make_project(root, '\n[e2e]\npython = "tools/py"\n')


def test_e2e_tools_run_asks_pytest_for_junit_in_record_folder(tmp_path: Path) -> None:
    """T-29, 설계 §4: pytest 에 --junitxml=<out_dir>/junit.xml 을 더한다."""
    root = _project(tmp_path)
    runner = FakeRunner(root)
    out_dir = root.resolve() / RUN_DIR
    _tools(root, runner).run(out_dir)
    ((args, _, _),) = runner.pytest_calls()
    assert f"--junitxml={out_dir}/junit.xml" in args
    assert "e2e" in args


def test_e2e_tools_real_pytest_leaves_junit_xml(tmp_path: Path) -> None:
    """T-29: 실제 pytest 를 돌리면 기록 폴더의 junit.xml 에 E2E 시험이 남는다."""
    root = _project(tmp_path)
    (root / "e2e" / "conftest.py").write_text("", encoding="utf-8")
    env = {**os.environ, "SF_E2E_PYTHON": sys.executable, "PYTHONDONTWRITEBYTECODE": "1"}
    out_dir = root.resolve() / RUN_DIR
    run = E2EGateTools(root, environ=env).run(out_dir)
    assert run.exit_code == 0
    tree = ElementTree.parse(out_dir / "junit.xml")
    names = {c.get("name") for c in tree.iter("testcase")}
    assert names == {"test_register", "test_return", "test_excel"}
