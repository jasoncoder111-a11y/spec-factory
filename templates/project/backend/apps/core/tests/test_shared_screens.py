"""공통 화면: 엑셀 가져오기, 백업·되돌리기, 정보. 시험 전용 상자 화면을 빌려 쓴다.

이 파일은 ROOT_URLCONF 로도 쓴다. 값은 모두 지어낸 것이다.
"""

import io
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import include, path
from django.utils import timezone
from openpyxl import load_workbook

from apps.core.domain import (
    BackupFailed,
    ExcelForm,
    NoticesUnreadable,
    PcIdentity,
    RestoreFailed,
    RestoreIncomplete,
)
from apps.core.excel import registry
from apps.core.excel.columns import number, text, writer
from apps.core.excel.workbook import write_export
from apps.core.models import Backup, ImportLog
from apps.core.screens import ScreenSet
from apps.core.tests.test_screens import BOX, BoxInput, FakeBox, create, update

COLUMNS = (text("이름", "code"), number("크기", "size"))
FORM = ExcelForm("상자", "상자", 1, FakeBox, COLUMNS, writer(COLUMNS, BoxInput, create, update))
OTHER_PC = PcIdentity("00000000-0000-4000-8000-0000000000b2", "다른 PC")
SYSTEM = "apps.core.system_screens"
urlpatterns = [
    *ScreenSet([replace(BOX, imports=True)]).urls(),
    path("api/v1/core/", include("apps.core.excel.urls")),
]


@override_settings(ROOT_URLCONF=__name__)
class SharedScreenTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with connection.schema_editor() as editor:
            editor.create_model(FakeBox)
        super().setUpClass()

    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        with connection.schema_editor() as editor:
            editor.delete_model(FakeBox)

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(override_settings(DATA_DIR=Path(folder.name)))
        self.enterContext(patch.dict(registry._FORMS, {FORM.name: FORM}))
        self.box = FakeBox._default_manager.create(code="가")

    # --- 엑셀 가져오기 ---

    def _file(self, *edits: tuple[int, int, object]) -> bytes:
        """지금 자료를 내보내 (행, 열, 값)을 고친 파일. 4열이 이름, 5열이 크기다."""
        rows = FakeBox._default_manager.all()
        book = load_workbook(io.BytesIO(write_export(FORM, rows, OTHER_PC, timezone.now())))
        for row, column, value in edits:
            book.worksheets[0].cell(row, column).value = value  # type: ignore[assignment]
        out = io.BytesIO()
        book.save(out)
        return out.getvalue()

    def _upload(self, data: bytes, name: str = "a.xlsx") -> Any:
        file = SimpleUploadedFile(name, data)
        return self.client.post("/boxes/import", {"file": file}, follow=True)

    def _apply(self, **data: str) -> Any:
        log = ImportLog.objects.get()
        return self.client.post(f"/imports/{log.id}/apply", data, follow=True)

    def _code(self) -> str:
        self.box.refresh_from_db()
        return self.box.code

    def test_new_and_changed_rows_are_applied_after_the_preview(self) -> None:
        self.assertContains(self.client.get("/boxes"), 'href="/boxes/import"')
        self.assertContains(self.client.get("/boxes/import"), "엑셀 가져오기 · 상자")
        page = self._upload(self._file((2, 4, "나"), (3, 4, "새것"), (3, 5, 3)))
        for summary in ("새 행 1", "바뀐 행 1", "2행 반영"):
            self.assertContains(page, summary)
        self.assertEqual(self._code(), "가")
        self.assertContains(self._apply(), "가져오기 완료: 새 행 1 · 수정 1")
        self.assertEqual((self._code(), FakeBox._default_manager.count()), ("나", 2))
        self.assertEqual(Backup.objects.get().reason, "import")
        self.assertContains(self._apply(), "BR-27", status_code=422)

    def test_wrong_rows_are_listed_and_skipped(self) -> None:
        page = self._upload(self._file((2, 5, 10)))
        self.assertContains(page, "크기: ")
        self.assertContains(page, "오류 목록 엑셀로 받기")
        self.assertContains(page, "반영할 행이 없습니다.")

    def _conflict(self) -> Any:
        """파일을 만든 뒤 내 PC 에서도 고친다."""
        data = self._file((2, 4, "파일값"))
        FakeBox._default_manager.filter(pk=self.box.pk).update(
            code="내값", updated_at=timezone.now() + timedelta(hours=1)
        )
        return self._upload(data)

    def test_a_conflict_must_be_chosen(self) -> None:
        page = self._conflict()
        for shown in ("충돌 1/1", "파일값", "내값", "다름"):
            self.assertContains(page, shown)
        self.assertContains(self._apply(seen="2:1"), "고르지 않은 충돌", status_code=422)
        bad = self._apply(**{"seen": "2:1", "choice-2": "x"})
        self.assertContains(bad, "올바르지 않습니다", status_code=422)
        self.assertContains(
            self._apply(**{"seen": "x", "choice-2": "file"}), "올바르지", status_code=422
        )
        self.assertEqual(self._code(), "내값")
        self._apply(**{"seen": "2:1", "choice-2": "file"})
        self.assertEqual(self._code(), "파일값")

    def test_a_row_changed_after_the_preview_is_asked_again(self) -> None:
        self._conflict()
        FakeBox._default_manager.update(row_version=5, code="또바뀜")
        page = self._apply(**{"seen": "2:1", "choice-2": "file"})
        self.assertContains(page, "다시 고르세요", status_code=422)
        self.assertEqual(self._code(), "또바뀜")

    def test_files_that_cannot_be_read_are_refused(self) -> None:
        self.assertContains(self.client.post("/boxes/import"), "파일을 고르세요", status_code=422)
        self.assertContains(self._upload(b"x"), "읽을 수 없습니다", status_code=422)
        self.assertContains(self._upload(b"x", "a.csv"), 'role="alert"', status_code=422)
        self.assertContains(
            self._upload(self._file((1, 5, "딴 열"))), "빠진 열: 크기", status_code=422
        )
        newer = ExcelForm("상자", "상자", 2, FakeBox, COLUMNS, FORM.write)
        data = write_export(newer, [], OTHER_PC, timezone.now())
        self.assertContains(self._upload(data), "양식 v2", status_code=422)
        other = ExcelForm("딴 양식", "딴 양식", 1, FakeBox, COLUMNS, FORM.write)
        data = write_export(other, [], OTHER_PC, timezone.now())
        self.assertContains(self._upload(data), "상자 양식이 아닙니다", status_code=422)
        self.assertFalse(ImportLog.objects.exists())

    def test_a_lost_file_or_record_is_explained(self) -> None:
        self._conflict()
        log = ImportLog.objects.get()
        for stored in Path(tempfile.gettempdir()).glob(f"*/imports/{log.id}.xlsx"):
            stored.unlink()
        self.assertContains(self.client.get(f"/imports/{log.id}"), "보관한 파일을 읽을 수 없습니다")
        page = self._apply(**{"seen": "2:1", "choice-2": "mine"})
        self.assertContains(page, "보관한 파일을 읽을 수 없습니다", status_code=422)
        self.assertEqual(self.client.get(f"/imports/{uuid.uuid4()}").status_code, 404)

    def test_nothing_is_changed_when_the_backup_fails(self) -> None:
        self._upload(self._file((2, 4, "나")))
        with patch("apps.core.import_screens.create_backup", side_effect=BackupFailed("디스크")):
            self.assertContains(self._apply(), "디스크", status_code=422)
        self.assertEqual(self._code(), "가")

    # --- 백업·정보 ---

    def test_back_up_now(self) -> None:
        self.assertContains(self.client.get("/system/backups"), "아직 백업이 없습니다.")
        page = self.client.post("/system/backups/new", follow=True)
        self.assertContains(page, "지금 상태를 백업했습니다.")
        self.assertContains(page, "직접 백업")
        self.assertContains(page, "이 시점으로 되돌리기")
        self.assertEqual(self.client.get("/system/backups/new").status_code, 405)
        with patch(f"{SYSTEM}.create_backup", side_effect=BackupFailed("디스크가 찼습니다.")):
            page = self.client.post("/system/backups/new", follow=True)
        self.assertContains(page, '<p role="alert">디스크가 찼습니다.</p>', html=True)

    @contextmanager
    def _restoring(self, error: Exception | None) -> Iterator[Any]:
        with patch(f"{SYSTEM}.restore_backup", side_effect=error) as restore:
            yield restore

    def test_restore_reports_what_happened(self) -> None:
        self.client.post("/system/backups/new")
        item = Backup.objects.get()
        url = f"/system/backups/{item.pk}/restore"
        kept = "지금 데이터는 그대로입니다"
        for error, shown, says_kept in (
            (None, "선택한 시점으로 되돌렸습니다.", False),
            (RestoreFailed("파일이 없습니다."), "파일이 없습니다.", True),
            (RestoreIncomplete("복구하지 못했습니다."), "복구하지 못했습니다.", False),
        ):
            with self.subTest(shown), self._restoring(error) as restore:
                page = self.client.post(url, follow=True)
                self.assertEqual(restore.call_args.args[0], item)
                self.assertContains(page, shown)
                self.assertEqual(kept in page.content.decode(), says_kept)
        missing = self.client.post(f"/system/backups/{uuid.uuid4()}/restore")
        self.assertEqual(missing.status_code, 404)

    def test_about(self) -> None:
        self.assertContains(self.client.get("/system/about"), "오픈소스 고지")
        with patch(f"{SYSTEM}.read_notices", side_effect=NoticesUnreadable("고지가 깨졌습니다.")):
            self.assertContains(self.client.get("/system/about"), "고지가 깨졌습니다.")
