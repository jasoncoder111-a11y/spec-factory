"""T-22 화면 자원(htmx·글꼴)을 생성 시스템 템플릿의 frontend/static/ 에 파일로 포함하는 테스트.

관련: T-22, AC-17.2, BR-24, NFR-08, 아키텍처 §7.2·§10(htmx 0BSD), PRD §6.2(static/ 에 htmx·글꼴).
구현 없이 먼저 작성한 테스트다.
"""

from __future__ import annotations

from pathlib import Path

from sf.adapters.project_files import TemplateProjectFiles
from sf.gate.scans import classify_license, external_url_findings

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "templates" / "project" / "frontend" / "static"
HTMX = STATIC / "vendor" / "htmx"
FONT = STATIC / "vendor" / "pretendard"
FONT_FILES = ("Pretendard-Regular.woff2", "Pretendard-Bold.woff2")


def test_htmx_is_bundled_with_its_license() -> None:
    """T-22: htmx 는 CDN 이 아니라 static/ 의 파일이고, 라이선스(0BSD) 전문이 옆에 있다."""
    script = (HTMX / "htmx.min.js").read_text(encoding="utf-8")
    assert 'version:"2.0.11"' in script.replace(" ", "")
    license_text = (HTMX / "LICENSE").read_text(encoding="utf-8")
    assert "Zero-Clause BSD" in license_text
    assert classify_license("0BSD") == "allowed"


def test_korean_font_is_bundled_as_woff2_with_ofl_license() -> None:
    """T-22, NFR-08: 글꼴 파일(woff2)과 OFL 전문이 있고, @font-face 는 상대 경로만 쓴다."""
    for name in FONT_FILES:
        assert (FONT / name).read_bytes()[:4] == b"wOF2"
    assert "SIL Open Font License" in (FONT / "LICENSE").read_text(encoding="utf-8")
    css = (FONT / "pretendard.css").read_text(encoding="utf-8")
    for name in FONT_FILES:
        assert f"url('./{name}')" in css
    assert classify_license("OFL-1.1") == "allowed"


def test_static_assets_have_no_external_addresses() -> None:
    """T-22, 검사 15: 포함한 자원 안에도 외부 주소가 없다 (관문이 보는 확장자만)."""
    files = {
        p.relative_to(STATIC).as_posix(): p.read_text(encoding="utf-8")
        for p in STATIC.rglob("*")
        if p.is_file() and p.suffix != ".woff2"
    }
    assert files
    assert external_url_findings(files) == []


def test_sf_new_copies_binary_font_files_unchanged(tmp_path: Path) -> None:
    """T-22, 아키텍처 §7.2: sf new 는 글꼴 같은 바이너리 파일을 바이트 그대로 복사한다."""
    target = tmp_path / "edu-record"
    written = TemplateProjectFiles(ROOT / "templates" / "project").create(target, "edu-record")
    for name in FONT_FILES:
        copied = target / "frontend" / "static" / "vendor" / "pretendard" / name
        assert copied.read_bytes() == (FONT / name).read_bytes()
    assert "frontend/static/vendor/htmx/htmx.min.js" in written
