"""T-28 템플릿 packaging/docs/README.txt (설치·사용 설명서 틀) 정적 검사.

관련: T-28, F-17, AC-17.2, SC-06.E3, 7-cli-spec §5. 설계: sf-pilot/t28-design.md §4.
구현 없이 먼저 작성한 테스트다.

구현이 맞춰야 할 것
===================

templates/project/packaging/docs/README.txt (한국어, UTF-8, 업무 문구 없음)
    - `{{project}}` 는 sf new 가 바꾼다. sf build-kit 이 @PROJECT@ @VERSION@ @COMMIT@ @PYTHON@ 를
      채운다 (자리표시자가 틀에 있어야 한다). 묶음 해시 자리표시자(@KIT_SHA256@ 등)는 없다.
    - 설치(폴더 복사·실행 파일 더블클릭·Python 과 인터넷 불필요·데이터 폴더), 해시 확인
      PowerShell 한 줄과 release.json 한 파일이 목록에서 빠진다는 설명, 새 버전으로 바꾸기,
      백업·되돌리기, 정보 화면에서 버전·커밋·묶음 해시 대조, "사용 방법" 절(프로젝트가 채움).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from sf.adapters.project_files import TemplateProjectFiles

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "project"
README = TEMPLATE / "packaging" / "docs" / "README.txt"
BUSINESS_WORDS = ["비품", "대여", "equipment", "loan", "Equipment"]
HASH_ONE_LINER = (
    "Get-Content .\\SHA256SUMS.txt -Encoding UTF8 | ForEach-Object { $h, $p = $_ -split '  ', 2; "
    "if ((Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash -ne $h.ToUpper()) "
    '{ "다름: $p" } }'
)


def _text() -> str:
    return README.read_text(encoding="utf-8-sig")


def test_readme_template_exists_and_is_utf8() -> None:
    """T-28: 파일이 있고 UTF-8 로 읽힌다 (메모장에서 열리도록 BOM 은 있어도 없어도 된다)."""
    assert README.is_file()
    assert len(_text().splitlines()) > 15


@pytest.mark.parametrize("placeholder", ["@PROJECT@", "@VERSION@", "@COMMIT@", "@PYTHON@"])
def test_readme_template_has_placeholders_that_build_kit_fills(placeholder: str) -> None:
    """T-28, AC-17.2: sf build-kit 이 채우는 자리표시자가 틀에 있다."""
    assert placeholder in _text()


def test_readme_template_does_not_use_kit_hash_placeholder() -> None:
    """T-28, 설계 §2: 묶음 해시는 자기 순환이라 설명서에 넣지 않는다."""
    assert "@KIT_SHA256@" not in _text() and "@BUNDLE_SHA256@" not in _text()


def test_readme_template_has_hash_check_one_liner() -> None:
    """T-28, AC-17.4: 해시 확인 PowerShell 한 줄이 그대로 들어 있다."""
    assert HASH_ONE_LINER in [ln.strip() for ln in _text().splitlines()]


def test_readme_template_explains_release_json_exclusion() -> None:
    """T-28, 사용자 결정 1: release.json 한 파일이 목록에서 빠진다고 설명한다."""
    text = _text()
    assert "release.json" in text and "SHA256SUMS.txt" in text
    assert "빠" in text[text.index("release.json") - 200 : text.index("release.json") + 200]


@pytest.mark.parametrize(
    "needle",
    [
        "설치",
        "Python",
        "인터넷",
        "데이터 폴더",
        "새 버전",
        "백업",
        "되돌",
        "정보 화면",
        "사용 방법",
    ],
)
def test_readme_template_covers_install_and_operation_topics(needle: str) -> None:
    """T-28, SC-06.E3: 설치·새 버전으로 바꾸기·백업·되돌리기·정보 화면 대조·사용 방법 절."""
    assert needle in _text()


def test_readme_template_has_no_business_words() -> None:
    """T-28: 업무 문구가 없다 (사용 방법 절은 프로젝트가 채운다)."""
    found = [w for w in BUSINESS_WORDS if w in _text()]
    assert not found, found


def test_stamped_project_readme_has_project_name_filled(tmp_path: Path) -> None:
    """T-28: 템플릿을 찍으면 {{project}} 가 프로젝트 이름으로 바뀌고 @…@ 자리표시자는 남는다."""
    target = tmp_path / "edu-record"
    TemplateProjectFiles(TEMPLATE).create(target, "edu-record")
    text = (target / "packaging" / "docs" / "README.txt").read_text(encoding="utf-8-sig")
    assert "{{project}}" not in text
    assert "@VERSION@" in text and "@COMMIT@" in text
