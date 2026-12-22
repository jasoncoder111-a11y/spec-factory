"""PC 식별을 설치 고유 ID 로 (G2-01, K-07, AC-16.4, ERD §5.2). 값은 모두 지어낸 것이다.

컴퓨터 이름은 PC 마다 같을 수 있어 PC 를 가리는 값으로 쓰지 않는다. 데이터 폴더에 처음 만든
설치 ID 를 쓰고, 사람이 읽을 컴퓨터 이름은 함께 남기기만 한다.
"""

import io
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest import mock

from django.test import RequestFactory, SimpleTestCase, override_settings
from openpyxl import Workbook, load_workbook

from apps.core.domain import Column, ExcelForm, PcIdentity, as_install_id
from apps.core.excel.views import export_view
from apps.core.excel.workbook import read_import, write_export
from apps.core.models import BaseRecord
from apps.core.services import INSTALL_ID_FILE, install_id, this_pc

NOW = datetime(2027, 1, 15, 9, 0, tzinfo=UTC)
FIRST = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
SECOND = uuid.UUID("00000000-0000-4000-8000-0000000000b2")
PC = PcIdentity(str(FIRST), "총무팀-PC")


def _form() -> ExcelForm:
    return ExcelForm(
        name="memos",
        title="메모",
        version=1,
        model=cast("type[BaseRecord]", BaseRecord),
        columns=(Column("메모", "note", from_cell=lambda cell: cell),),
        write=lambda instance, values: None,
    )


def _meta(data: bytes) -> dict[object, object]:
    book = load_workbook(io.BytesIO(data))
    return {row[0].value: row[1].value for row in book["_meta"].iter_rows(max_col=2)}


def _old_file(source_pc: str) -> bytes:
    """이 변경 전 앱이 내보낸 파일: _meta 의 source_pc 에 컴퓨터 이름만 있다."""
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["id", "row_version", "updated_at", "메모"])
    meta = book.create_sheet("_meta")
    for row in (("form_name", "memos"), ("form_version", 1), ("source_pc", source_pc)):
        meta.append(list(row))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


class InstallIdTests(SimpleTestCase):
    """설치 ID 파일 (G2-01, K-07)."""

    def setUp(self) -> None:
        self.data_dir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "data"

    def test_first_call_creates_the_file_and_later_calls_reuse_it(self) -> None:
        """G2-01, K-07: 첫 실행에 uuid 를 만들어 데이터 폴더에 두고 그 뒤로는 같은 값을 쓴다."""
        made = iter([FIRST, SECOND])
        self.assertEqual(install_id(self.data_dir, lambda: next(made)), str(FIRST))
        self.assertEqual(install_id(self.data_dir, lambda: next(made)), str(FIRST))
        path = self.data_dir / INSTALL_ID_FILE
        self.assertEqual(path.read_text(encoding="utf-8").strip(), str(FIRST))

    def test_no_temporary_file_is_left_behind(self) -> None:
        """G2-01, K-07: 임시 파일에 쓴 뒤 바꿔 끼워 반쯤 쓴 파일이나 임시 파일이 남지 않는다."""
        install_id(self.data_dir, lambda: FIRST)
        self.assertEqual([p.name for p in self.data_dir.iterdir()], [INSTALL_ID_FILE])

    def test_damaged_file_is_replaced_with_a_new_id(self) -> None:
        """G2-01, K-07: 내용이 UUID 가 아니면 새 ID 를 만든다. 다른 PC 로 보여 충돌로 묻는다."""
        self.data_dir.mkdir()
        (self.data_dir / INSTALL_ID_FILE).write_text("총무팀-PC", encoding="utf-8")
        self.assertEqual(install_id(self.data_dir, lambda: SECOND), str(SECOND))
        self.assertEqual(install_id(self.data_dir, lambda: FIRST), str(SECOND))

    def test_this_pc_pairs_install_id_with_computer_name(self) -> None:
        """G2-01, K-07: 이 PC 는 설치 ID 와 사람이 읽는 컴퓨터 이름의 쌍이다."""
        install_id(self.data_dir, lambda: FIRST)
        self.assertEqual(this_pc(self.data_dir, "총무팀-PC"), PC)

    def test_as_install_id_accepts_only_uuid_text(self) -> None:
        """G2-01, K-07: UUID 글자만 설치 ID 다. 컴퓨터 이름·빈 값은 "" (알 수 없음)."""
        self.assertEqual(as_install_id(str(FIRST).upper()), str(FIRST))
        for raw in ("총무팀-PC", "", None, 7):
            with self.subTest(raw=raw):
                self.assertEqual(as_install_id(raw), "")


class ExportMetaTests(SimpleTestCase):
    """내보낸 파일의 _meta (G2-01, K-07, ERD §5.2)."""

    def test_export_writes_install_id_and_computer_name(self) -> None:
        """G2-01, K-07: source_pc 는 설치 ID, source_pc_name 은 컴퓨터 이름이다."""
        meta = _meta(write_export(_form(), [], PC, NOW))
        self.assertEqual((meta["source_pc"], meta["source_pc_name"]), (str(FIRST), "총무팀-PC"))

    def test_read_import_returns_install_id_and_computer_name(self) -> None:
        """G2-01, K-07: 가져올 때 설치 ID 로 PC 를 가리고 이름은 보이기 위해 함께 읽는다."""
        sheet = read_import(write_export(_form(), [], PC, NOW), _form())
        self.assertEqual((sheet.source_pc, sheet.source_pc_name), (str(FIRST), "총무팀-PC"))

    def test_old_file_with_only_computer_name_has_unknown_install_id(self) -> None:
        """G2-01, K-07: 옛 파일은 설치 ID 를 모른다(""). 이름은 보이도록 남긴다."""
        sheet = read_import(_old_file("총무팀-PC"), _form())
        self.assertEqual((sheet.source_pc, sheet.source_pc_name), ("", "총무팀-PC"))


class _Rows:
    _default_manager = type("M", (), {"all": staticmethod(lambda: [])})()


class ExportViewPcTests(SimpleTestCase):
    """공통 내보내기 뷰가 이 설치의 ID 를 쓴다 (G2-01, K-07, API-C09)."""

    def test_export_view_uses_install_id_of_data_dir(self) -> None:
        """G2-01, K-07, API-C09: 데이터 폴더의 설치 ID 와 이 PC 의 이름이 파일에 들어간다."""
        data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        install_id(data_dir, lambda: FIRST)
        form = ExcelForm("memos", "메모", 1, cast("type[BaseRecord]", _Rows), (), print)
        with (
            override_settings(DATA_DIR=data_dir),
            mock.patch("apps.core.excel.views.platform.node", return_value="총무팀-PC"),
        ):
            response = export_view(form)(RequestFactory().get("/export"))
        meta = _meta(response.content)
        self.assertEqual((meta["source_pc"], meta["source_pc_name"]), (str(FIRST), "총무팀-PC"))
