"""T-23 프로젝트 템플릿 e2e/ 테스트.

관련: T-23, F-01, F-09, PRD §7.2 검사 15·16, BR-24, 아키텍처 §5.
구현 없이 먼저 작성한 테스트다.

인터페이스: `templates/project/e2e/` 에 conftest.py, requirements.txt, e2e_settings.py, README.md.
conftest 는 SF_NET_LOG 가 있으면 막은 브라우저 요청을 `browser <URL>` 로 적고, 서버 프로세스에
os.environ 을 물려준다. 업무 시나리오(test_sc*, seed_data)는 담지 않는다. 템플릿 sf.toml 에
`[e2e] python = "e2e/.venv/bin/python"`.
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

from sf.adapters.project_files import TemplateProjectFiles

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = ROOT / "templates" / "project"
E2E = TEMPLATE_ROOT / "e2e"
EXTERNAL_URL = re.compile(
    r"""(?:https?:)?//(?!127\.0\.0\.1|localhost)[A-Za-z0-9-]+\.[A-Za-z]{2,}"""
)


def _text(name: str) -> str:
    return (E2E / name).read_text(encoding="utf-8")


def test_template_e2e_has_the_generic_files() -> None:
    for name in ("conftest.py", "requirements.txt", "e2e_settings.py", "README.md"):
        assert (E2E / name).is_file(), name


def test_template_e2e_has_no_business_scenarios() -> None:
    """업무와 무관한 틀만 담는다: test_sc*.py, seed_data.py, 업무 ui 모듈이 없다."""
    names = {p.name for p in E2E.rglob("*") if p.is_file()}
    assert not [n for n in names if re.match(r"test_sc\d+", n)]
    assert "seed_data.py" not in names and "ui.py" not in names
    assert "from ui import" not in _text("conftest.py")


def test_template_conftest_is_valid_python_and_uses_net_log() -> None:
    source = _text("conftest.py")
    ast.parse(source)
    assert "SF_NET_LOG" in source and "browser " in source
    assert "127.0.0.1" in source and "route" in source
    assert "os.environ" in source  # 서버 프로세스에 환경을 물려 가드가 따라간다


def test_template_requirements_name_playwright_and_pytest() -> None:
    names = {
        re.split(r"[<>=!~\[ ;]", line.strip(), maxsplit=1)[0].lower()
        for line in _text("requirements.txt").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert {"playwright", "pytest"} <= names


def test_template_e2e_has_no_external_addresses() -> None:
    """검사 15 정적: e2e/ 의 모든 파일에 외부 주소가 없다."""
    for path in E2E.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            found = EXTERNAL_URL.findall(path.read_text(encoding="utf-8"))
            assert found == [], f"{path.relative_to(TEMPLATE_ROOT)}: {found}"


def test_template_sf_toml_declares_e2e_python() -> None:
    text = (TEMPLATE_ROOT / "sf.toml").read_text(encoding="utf-8")
    assert tomllib.loads(text)["e2e"]["python"] == "e2e/.venv/bin/python"


def test_new_project_copy_contains_e2e(tmp_path: Path) -> None:
    target = tmp_path / "edu-record"
    TemplateProjectFiles(TEMPLATE_ROOT).create(target, "edu-record")
    assert (target / "e2e" / "conftest.py").is_file()
    assert tomllib.loads((target / "sf.toml").read_text(encoding="utf-8"))["e2e"]["python"]
