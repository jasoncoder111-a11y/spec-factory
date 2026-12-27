"""core 장애 경로 테스트 (G2-01, K-10, A08-02, API-C05~C07, BR-25, BR-26, BR-27).

apps/core 를 커버리지 관문에 넣으며 빠져 있던 실패 경로를 채운다. 값은 모두 지어낸 것이다.
업무 모델 없이 시험하려고 양식은 열마다 from_cell 을 주거나 core 의 모델을 빌려 쓴다.
"""

import contextlib
import hashlib
import io
import sqlite3
import tempfile
import uuid
import zipfile
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

from django.db import DatabaseError
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from openpyxl import Workbook

from apps.core.domain import BackupFailed, Column, ExcelForm, RestoreFailed
from apps.core.excel import registry
from apps.core.excel.views import export_view
from apps.core.excel.workbook import read_import
from apps.core.models import Backup, BaseRecord, ImportLog
from apps.core.services import restore_backup, unknown_migrations

IMPORTS = "/api/v1/core/imports"
FORM_NAME = "memos"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
RECORD_ID = "00000000-0000-4000-8000-000000000001"


def _text(cell: object) -> str:
    return "" if cell is None else str(cell)


def _form(version: int = 1, model: Any = BaseRecord) -> ExcelForm:
    return ExcelForm(
        name=FORM_NAME,
        title="메모",
        version=version,
        model=cast("type[BaseRecord]", model),
        columns=(Column("메모", "note", from_cell=_text),),
        write=lambda instance, values: None,
    )


def _book(
    meta: dict[str, object] | None,
    rows: Sequence[Sequence[object]] = (),
    headers: tuple[str, ...] = ("id", "row_version", "updated_at", "메모"),
) -> bytes:
    """openpyxl 로 직접 만든 가져올 파일. meta 가 None 이면 _meta 시트가 없다."""
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
    if meta is not None:
        hidden = book.create_sheet("_meta")
        for key, value in meta.items():
            hidden.append([key, value])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _meta(version: int = 1) -> dict[str, object]:
    return {"form_name": FORM_NAME, "form_version": version, "source_pc": "PC-A"}


def _upload(client: Client, data: bytes, name: str = "메모.xlsx") -> Any:
    file = io.BytesIO(data)
    file.name = name
    return client.post(IMPORTS, {"file": file, "form": FORM_NAME})


class _ImportCase(TestCase):
    def setUp(self) -> None:
        self.data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(DATA_DIR=self.data_dir))
        self.enterContext(mock.patch.dict(registry._FORMS, {FORM_NAME: _form()}))


class ImportUploadFailureTests(_ImportCase):
    """API-C06 가 받지 않는 파일 (G2-01, A08-02, AC-16.5, BR-26)."""

    def test_upload_without_csrf_token_is_403(self) -> None:
        """G2-01, API-C06: CSRF 토큰 없는 업로드는 403 validation_error 이고 기록이 없다."""
        response = _upload(Client(enforce_csrf_checks=True), _book(_meta()))
        self.assertEqual((response.status_code, response.json()["code"]), (403, "validation_error"))
        self.assertFalse(ImportLog.objects.exists())

    def test_macro_workbook_is_400(self) -> None:
        """G2-01, API-C06, 7-cli-spec §7: vbaProject.bin 이 든 파일은 400 이다."""
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("xl/vbaProject.bin", b"macro")
        response = _upload(self.client, out.getvalue())
        self.assertEqual(response.status_code, 400)
        self.assertIn("매크로", response.json()["fields"]["file"][0])

    def test_broken_file_is_400_with_reason(self) -> None:
        """G2-01, API-C06: xlsx 로 읽을 수 없는 파일은 400 validation_error 와 사유다."""
        response = _upload(self.client, b"not a workbook")
        body = response.json()
        self.assertEqual((response.status_code, body["code"]), (400, "validation_error"))
        self.assertIn("읽을 수 없습니다", body["fields"]["file"][0])
        self.assertFalse(ImportLog.objects.exists())

    def test_file_too_big_when_unpacked_is_400(self) -> None:
        """G2-01, API-C06: 압축을 풀면 상한을 넘는 파일은 열지 않고 400 이다."""
        with mock.patch("apps.core.excel.workbook.MAX_UNPACKED_BYTES", 10):
            response = _upload(self.client, _book(_meta()))
        self.assertEqual(response.status_code, 400)
        self.assertIn("너무 큽니다", response.json()["fields"]["file"][0])

    def test_other_form_version_is_409(self) -> None:
        """G2-01, API-C06, AC-16.5, BR-26: 양식 버전이 다르면 409 form_version_mismatch."""
        response = _upload(self.client, _book(_meta(version=2)))
        self.assertEqual(
            (response.status_code, response.json()["code"]), (409, "form_version_mismatch")
        )

    def test_file_without_meta_sheet_is_409(self) -> None:
        """G2-01, API-C06, BR-26: _meta 시트가 없으면 다른 양식으로 보고 409 이다."""
        response = _upload(self.client, _book(None))
        self.assertEqual(
            (response.status_code, response.json()["code"]), (409, "form_version_mismatch")
        )


class ImportApplyFailureTests(_ImportCase):
    """API-C07 반영이 실패하는 경로 (G2-01, A08-02, BR-25, BR-27)."""

    def _log(self, status: str = ImportLog.Status.PREVIEW) -> ImportLog:
        return ImportLog.objects.create(
            file_name="메모.xlsx", form_name=FORM_NAME, form_version=1, source_pc="", status=status
        )

    def _store(self, log: ImportLog) -> None:
        folder = self.data_dir / "imports"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{log.id}.xlsx").write_bytes(_book(_meta()))

    def _apply(self, log_id: object, body: object = None, client: Client | None = None) -> Any:
        return (client or self.client).post(
            f"{IMPORTS}/{log_id}/apply", body or {}, content_type="application/json"
        )

    def test_apply_without_csrf_token_is_403(self) -> None:
        """G2-01, API-C07: CSRF 토큰 없는 반영은 403 이고 상태가 그대로다."""
        log = self._log()
        response = self._apply(log.id, client=Client(enforce_csrf_checks=True))
        self.assertEqual(response.status_code, 403)
        log.refresh_from_db()
        self.assertEqual(log.status, ImportLog.Status.PREVIEW)

    def test_unknown_log_is_404(self) -> None:
        """G2-01, API-C07: 없는 가져오기 기록은 404 not_found."""
        response = self._apply(uuid.UUID(RECORD_ID))
        self.assertEqual((response.status_code, response.json()["code"]), (404, "not_found"))

    def test_resolution_key_that_is_not_a_row_number_is_400(self) -> None:
        """G2-01, API-C07, AC-16.4: 충돌 선택의 키가 행 번호가 아니면 400 validation_error."""
        response = self._apply(self._log().id, {"resolutions": {"둘째": "file"}})
        body = response.json()
        self.assertEqual((response.status_code, body["code"]), (400, "validation_error"))
        self.assertIn("resolutions", body["fields"])

    def test_applied_log_is_422_br27(self) -> None:
        """G2-01, API-C07, BR-27: 이미 반영한 기록은 422 business_rule_violation BR-27."""
        response = self._apply(self._log(ImportLog.Status.APPLIED).id)
        body = response.json()
        self.assertEqual((response.status_code, body["br_id"]), (422, "BR-27"))
        self.assertEqual(body["code"], "business_rule_violation")

    def test_missing_stored_file_is_400(self) -> None:
        """G2-01, API-C07: 보관한 업로드 파일이 없으면 500 이 아니라 400 이다."""
        response = self._apply(self._log().id)
        body = response.json()
        self.assertEqual((response.status_code, body["code"]), (400, "validation_error"))
        self.assertTrue(body["fields"]["file"])

    def test_backup_failure_is_500_and_nothing_is_applied(self) -> None:
        """G2-01, API-C07, BR-25: 반영 전 백업을 못 하면 500 이고 기록은 미리보기 그대로다."""
        log = self._log()
        self._store(log)
        failed = BackupFailed("백업 파일을 만들지 못했습니다.")
        with mock.patch("apps.core.excel.views.create_backup", side_effect=failed):
            response = self._apply(log.id)
        body = response.json()
        self.assertEqual((response.status_code, body["code"]), (500, "server_error"))
        self.assertIn("백업", body["message"])
        log.refresh_from_db()
        self.assertEqual(log.status, ImportLog.Status.PREVIEW)

    def test_apply_that_lands_while_backing_up_is_422_br27(self) -> None:
        """G2-01, API-C07, BR-27: 백업하는 사이 다른 요청이 반영했으면 두 번 반영하지 않는다."""
        log = self._log()
        self._store(log)

        def other_request_applies(*args: object) -> Backup:
            ImportLog.objects.filter(pk=log.pk).update(status=ImportLog.Status.APPLIED)
            return Backup.objects.create(
                file_name="b.sqlite3", reason="import", app_version="0", size_bytes=0, sha256=""
            )

        with mock.patch("apps.core.excel.views.create_backup", side_effect=other_request_applies):
            response = self._apply(log.id)
        self.assertEqual((response.status_code, response.json()["br_id"]), (422, "BR-27"))


class ReadImportFailureTests(SimpleTestCase):
    """읽을 수는 있지만 값이 맞지 않는 칸 (G2-01, A08-02, AC-16.2, BR-27)."""

    def _form(self, *columns: Column) -> ExcelForm:
        # ImportLog 를 모델로 빌려 쓴다. 문자열 필드(file_name)와 역참조(issues)가 있다.
        return ExcelForm(FORM_NAME, "메모", 1, cast("type[BaseRecord]", ImportLog), columns, print)

    def test_formula_cell_is_read_as_text(self) -> None:
        """G2-01, BR-27, NFR-07: 수식 칸은 계산하지 않고 수식 글자 그대로 읽는다."""
        form = self._form(Column("메모", "note", from_cell=_text))
        sheet = read_import(_book(_meta(), [[RECORD_ID, 1, None, "=1+1"]]), form)
        self.assertEqual(sheet.rows[0].values, {"note": "=1+1"})

    def test_empty_text_cell_becomes_empty_string(self) -> None:
        """G2-01, AC-16.1: 빈 칸은 null 을 받지 않는 문자열 필드에서 "" 이다."""
        form = self._form(Column("파일", "file_name"))
        headers = ("id", "row_version", "updated_at", "파일")
        sheet = read_import(_book(_meta(), [[RECORD_ID, 1, None, None]], headers), form)
        self.assertEqual(sheet.rows[0].values, {"file_name": ""})

    def test_a_wrong_date_names_the_column(self) -> None:
        """AC-16.2: 날짜가 아닌 칸은 어느 열인지 말하고, 목록 표기([...])를 보이지 않는다."""
        form = self._form(Column("가져온 날", "created_at"))
        headers = ("id", "row_version", "updated_at", "가져온 날")
        sheet = read_import(_book(_meta(), [[RECORD_ID, 1, None, "내일"]], headers), form)
        message = sheet.rows[0].values["__error__"]
        self.assertIn("가져온 날: ", message)
        self.assertNotIn('["', message)

    def test_column_bound_to_a_relation_marks_the_row_as_error(self) -> None:
        """G2-01, AC-16.2: 값을 적을 수 없는 필드(역참조)에 묶인 열은 그 행을 오류로 둔다."""
        form = self._form(Column("문제", "issues"))
        headers = ("id", "row_version", "updated_at", "문제")
        sheet = read_import(_book(_meta(), [[RECORD_ID, 1, None, "x"]], headers), form)
        self.assertIn("값을 읽을 수 없습니다", sheet.rows[0].values["__error__"])


class _Rows:
    """export_view 가 부르는 _default_manager.all() 만 흉내 낸다."""

    _default_manager = SimpleNamespace(all=lambda: [])


class ExportViewTests(TestCase):
    """공통 내보내기 뷰 (G2-01, A08-02, API-C09, AC-16.7)."""

    def setUp(self) -> None:
        self.data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(DATA_DIR=self.data_dir))
        self.view = export_view(_form(model=_Rows))

    def test_get_returns_xlsx_attachment_named_by_form(self) -> None:
        """G2-01, API-C09, AC-16.7: xlsx 첨부이고 파일명이 화면명_v양식버전_날짜다."""
        response = self.view(RequestFactory().get("/export"))
        self.assertEqual((response.status_code, response["Content-Type"]), (200, XLSX))
        self.assertIn("_v1_", response["Content-Disposition"])

    def test_post_is_405(self) -> None:
        """G2-01, API-C09: 내보내기는 GET 만 받는다."""
        self.assertEqual(self.view(RequestFactory().post("/export")).status_code, 405)


class RestoreFailureTests(TestCase):
    """백업 파일이 SQLite 지만 이 앱의 DB 가 아닌 경우 (G2-01, A08-02, API-C05, AC-15.7)."""

    def setUp(self) -> None:
        self.data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.data_dir / "backups").mkdir()
        self.path = self.data_dir / "backups" / "db_0.1.0_foreign.sqlite3"
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("CREATE TABLE other (x INTEGER)")

    def test_unknown_migrations_refuses_db_without_migration_table(self) -> None:
        """G2-01, A05-03: django_migrations 표가 없는 파일은 DatabaseError 로 알린다."""
        with self.assertRaises(DatabaseError):
            unknown_migrations(self.path)

    def test_restore_of_foreign_db_fails_without_new_backup(self) -> None:
        """G2-01, API-C05, AC-15.7: 읽지 못한 백업은 되돌리지 않고 새 백업도 만들지 않는다."""
        item = Backup.objects.create(
            file_name=self.path.name,
            reason="manual",
            app_version="0.1.0",
            size_bytes=self.path.stat().st_size,
            sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(),
        )
        with self.assertRaisesMessage(RestoreFailed, "읽지 못해"):
            restore_backup(item, self.data_dir, "0.1.0", item.created_at)
        self.assertEqual(list(Backup.objects.all()), [item])
