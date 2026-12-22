"""UI-01 공통 화면 디자인(app.css·app.js)을 생성 시스템 템플릿에 포함하는 테스트.

관련: UI-01, 아키텍처 §7.2(frontend/static/), PRD §6.2(static/ 에 CSS 포함), 검사 15(외부 주소).
"""

from __future__ import annotations

import re
from pathlib import Path

from sf.adapters.project_files import TemplateProjectFiles

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "templates" / "project" / "frontend"
CSS = FRONTEND / "static" / "css" / "app.css"
JS = FRONTEND / "static" / "js" / "app.js"
HELPERS = ("actions", "primary", "badge", "code", "date", "num", "state", "act", "wide")


def test_sf_new_copies_common_design_files(tmp_path: Path) -> None:
    """UI-01: sf new 로 만든 프로젝트에 app.css·app.js 가 그대로 들어간다."""
    target = tmp_path / "edu-record"
    written = TemplateProjectFiles(ROOT / "templates" / "project").create(target, "edu-record")
    assert "frontend/static/css/app.css" in written
    assert "frontend/static/js/app.js" in written
    copied = target / "frontend" / "static" / "css" / "app.css"
    assert copied.read_text(encoding="utf-8") == CSS.read_text(encoding="utf-8")


def test_css_defines_every_helper_class_named_in_agents() -> None:
    """UI-01: frontend/AGENTS.md 가 허용한 보조 클래스는 모두 app.css 에 정의돼 있다."""
    css = CSS.read_text(encoding="utf-8")
    agents = (FRONTEND / "AGENTS.md").read_text(encoding="utf-8")
    for name in HELPERS:
        assert re.search(rf"\.{name}\b", css), name
        assert re.search(rf"[`\"]{name}[`\"]", agents), name


def test_css_uses_only_local_resources() -> None:
    """UI-01, 검사 15: CSS 는 외부 글꼴·이미지를 불러오지 않는다."""
    css = CSS.read_text(encoding="utf-8")
    assert "@import" not in css
    assert "url(" not in css


def test_js_reports_htmx_failures_and_blocks_double_submit() -> None:
    """UI-01: 공통 동작은 htmx 실패 알림과 중복 제출 막기를 담는다."""
    js = JS.read_text(encoding="utf-8")
    for event in ("htmx:responseError", "htmx:sendError", "htmx:beforeRequest", "submit"):
        assert f'"{event}"' in js
    assert 'role", "alert"' in js
    assert "fetch(" not in js and "XMLHttpRequest" not in js
