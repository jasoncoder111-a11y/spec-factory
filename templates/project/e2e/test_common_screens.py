"""찍은 화면이 모두 열리고 엑셀·백업·정보가 되는지 본다 (공장 템플릿, T-35).

화면 메뉴를 읽어 스스로 찾아다니므로 어느 업무 앱에나 쓴다.
업무 규칙과 사용자 시나리오는 보지 않는다.
시나리오(SC-xx)의 시험은 프로젝트가 `test_scNN_<이름>.py` 로 따로 쓴다.
"""

from pathlib import Path

import pytest
from playwright.sync_api import expect

APPS = Path(__file__).resolve().parents[1] / "backend" / "apps"
pytestmark = pytest.mark.skipif(
    not any(path.parent.name != "core" for path in APPS.glob("*/screens.py")),
    reason="아직 업무 앱을 찍지 않았다 (sf stamp)",
)


def _menus(page):
    page.goto("/")
    links = page.locator("nav > a")
    return [(link.inner_text(), link.get_attribute("href")) for link in links.all()]


def _controls_have_labels(page):
    for control in page.locator("main form :is(input, select, textarea):visible").all():
        name = control.get_attribute("id")
        assert name and page.locator(f'label[for="{name}"]').count(), f"이름표 없는 입력: {name}"


def test_every_list_and_form_opens(servers, open_session):
    session = open_session(servers.serve(servers.prepare("common")))
    page = session.page
    menus = _menus(page)
    assert menus, "주 메뉴가 비어 있다"
    for number, (label, url) in enumerate(menus, start=1):
        page.goto(url)
        expect(page.get_by_role("heading", level=1)).to_have_text(label)
        expect(page.locator('nav a[aria-current="page"]')).to_have_text(label)
        expect(page.locator("tbody")).to_contain_text(f"등록한 {label} 자료가 없습니다.")
        session.shot(f"{number:02d}-{label}-목록")
        page.get_by_role("link", name=f"{label} 등록").click()
        expect(page.get_by_role("heading", level=1)).to_have_text(f"{label} 등록")
        expect(page.get_by_role("button", name="저장")).to_be_visible()
        _controls_have_labels(page)
        session.shot(f"{number:02d}-{label}-등록")
    session.assert_clean()


def test_every_exported_file_can_be_imported_again(servers, open_session, tmp_path):
    session = open_session(servers.serve(servers.prepare("excel")))
    page = session.page
    for label, url in _menus(page):
        page.goto(url)
        export = page.get_by_role("link", name="엑셀 내보내기")
        if not export.count():
            continue
        with page.expect_download() as download:
            export.click()
        file = tmp_path / f"{label}.xlsx"
        download.value.save_as(file)
        page.get_by_role("link", name="엑셀 가져오기").click()
        page.get_by_label("파일", exact=True).set_input_files(file)
        page.get_by_role("button", name="미리보기").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("엑셀 가져오기 미리보기")
        expect(page.locator("main")).to_contain_text("오류 0")
    session.shot("80-가져오기")
    session.assert_clean()


def test_backup_restore_and_about(servers, open_session):
    session = open_session(servers.serve(servers.prepare("system")))
    page = session.page
    page.goto("/system/backups")
    page.get_by_role("button", name="지금 백업").click()
    expect(page.get_by_role("status").first).to_contain_text("백업했습니다")
    session.shot("90-백업")
    page.get_by_role("button", name="되돌리기").first.click()
    expect(page.get_by_role("status").first).to_contain_text("되돌렸습니다")
    assert session.dialogs, "되돌리기 전에 묻지 않았다"
    page.goto("/system/about")
    expect(page.get_by_role("table", name="오픈소스 고지 목록")).to_contain_text("Django")
    session.shot("91-정보")
    session.assert_clean()
