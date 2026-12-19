"""T-22 화면 파일의 외부 주소 정적 검사 테스트 (검사 15).

관련: T-22, AC-17.2, BR-24, PRD §7.2 검사 15, NFR-07.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

from sf.gate.scans import external_url_findings


def _hosts(files: dict[str, str]) -> list[tuple[str, int | None, str]]:
    return [(f.path, f.line, f.message) for f in external_url_findings(files)]


def test_protocol_relative_script_in_template_fails() -> None:
    """T-22, AC-17.2: 스킴 없는 CDN 주소(//cdn...)도 템플릿에서 외부 주소로 잡는다."""
    files = {
        "frontend/templates/base.html": (
            "<html>\n"
            '<script src="//unpkg.com/htmx.org@2.0.4"></script>\n'
            "<link rel=\"stylesheet\" href='//cdn.jsdelivr.net/x.css'>\n"
        )
    }
    assert _hosts(files) == [
        ("frontend/templates/base.html", 2, "외부 주소: unpkg.com"),
        ("frontend/templates/base.html", 3, "외부 주소: cdn.jsdelivr.net"),
    ]


def test_css_url_and_import_to_external_font_fail() -> None:
    """T-22, BR-24: CSS 의 url(//...)·@import 로 외부 글꼴을 부르면 실패."""
    files = {
        "frontend/static/app.css": (
            "body { margin: 0; }\n"
            '@import "//fonts.googleapis.com/css2?family=Noto";\n'
            "@font-face { src: url(//fonts.gstatic.com/a.woff2); }\n"
        )
    }
    assert _hosts(files) == [
        ("frontend/static/app.css", 2, "외부 주소: fonts.googleapis.com"),
        ("frontend/static/app.css", 3, "외부 주소: fonts.gstatic.com"),
    ]


def test_local_static_paths_and_comments_pass() -> None:
    """T-22: static/ 의 상대·절대 경로, Python 주석·정수 나눗셈, 지역 주소는 외부 주소가 아니다."""
    files = {
        "frontend/templates/base.html": (
            "{% load static %}<script src=\"{% static 'htmx.min.js' %}\"></script>\n"
            '<link href="/static/app.css" rel="stylesheet">\n'
            '<a href="//localhost:8000/">홈</a>\n'
        ),
        "frontend/static/app.css": "@font-face { src: url(fonts/noto.woff2); }\n",
        "backend/apps/core/a.py": "half = total // 2\nx = a//b\n",
        "frontend/static/app.js": "// 외부 주소를 부르지 않는다 //cdn.example.net\n",
    }
    assert _hosts(files) == []
