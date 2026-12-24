"""T-35 새로 만든 프로젝트를 손대지 않고 실행 파일로 묶을 수 있는가 (T-27·T-28 재료)."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).parents[1] / "templates" / "project"
NOTICES = json.loads((ROOT / "packaging/notices.json").read_text(encoding="utf-8"))


def _name(text: str) -> str:
    return re.sub(r"[-_.]+", "-", text).lower()


def _version_of(path: str, pattern: str) -> str:
    found = re.search(pattern, (ROOT / path).read_text(encoding="utf-8"))
    assert found is not None
    return found[1]


def test_every_pinned_package_has_its_notice() -> None:
    """AC-17.4: base.txt 의 버전을 올리면 고지도 함께 고쳐야 한다."""
    pins = (ROOT / "backend/requirements/base.txt").read_text(encoding="utf-8")
    wanted = {_name(n): v for n, v in re.findall(r"^([\w.-]+)==(\S+)", pins, re.MULTILINE)}
    listed = {_name(e["name"]): e["version"] for e in NOTICES}
    assert wanted and wanted.items() <= listed.items()
    assert set(listed) - set(wanted) == {"htmx", "pretendard", "cpython"}


def test_bundled_assets_match_their_notices() -> None:
    listed = {e["name"]: e for e in NOTICES}
    htmx = _version_of("frontend/static/vendor/htmx/htmx.min.js", r'version:"([\d.]+)"')
    assert listed["htmx"]["version"] == htmx
    for name, folder in (("htmx", "htmx"), ("Pretendard", "pretendard")):
        text = (ROOT / f"frontend/static/vendor/{folder}/LICENSE").read_text(encoding="utf-8")
        assert listed[name]["text"].strip() == text.strip()


def test_every_notice_is_complete() -> None:
    for entry in NOTICES:
        assert all(str(entry.get(k, "")).strip() for k in ("name", "version", "license", "text"))


def test_new_projects_get_the_common_screen_e2e() -> None:
    """찍은 화면의 E2E 는 템플릿이 준다. 시나리오(SC)를 시험했다고 주장하지는 않는다."""
    source = (ROOT / "e2e/test_common_screens.py").read_text(encoding="utf-8")
    assert "pytestmark = pytest.mark.skipif(" in source
    assert not re.search(r"SC-\d", source)
