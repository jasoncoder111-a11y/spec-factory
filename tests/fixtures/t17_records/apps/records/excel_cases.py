"""T-17 엑셀 교환 시험 (Django TestCase). 관련: F-16, AC-16.1~16.8, BR-02, BR-25~27, NFR-07.

pytest 가 줍지 않도록 test_ 로 시작하지 않는다.
실행: manage.py test apps.records.excel_cases. 값은 모두 지어낸 고정값이다.
"""

import io
import tempfile
import uuid
import zipfile
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase, override_settings
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient

from apps.core.domain import BusinessRuleViolation, Column, FormVersionMismatch, export_filename
from apps.core.excel.views import export_view
from apps.core.excel.workbook import read_import, write_export, write_issues
from apps.core.models import Backup, ImportIssue, ImportLog
from apps.core.services import apply_import, create_backup, preview_import
from apps.records.excel.forms import RECORD_FORM
from apps.records.models import Record
from apps.records.services import write_record

NOW = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
FILE_NAME = "수강기록_v1_20270104.xlsx"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
IDS = [uuid.UUID(f"00000000-0000-4000-8000-00000000000{n}") for n in (1, 2, 3)]
FORMULA_NAME = "=SUM(A1:A3)"


class ExcelCase(TestCase):
    def setUp(self) -> None:
        self.data_dir = Path(tempfile.mkdtemp())
        override = override_settings(DATA_DIR=self.data_dir)
        override.enable()
        self.addCleanup(override.disable)
        rows = [
            ("E001", "김가나", date(2026, 1, 5), date(2026, 1, 9), False),
            ("E002", FORMULA_NAME, date(2026, 2, 2), date(2026, 2, 6), False),
            ("E003", "박다라", date(2026, 3, 2), date(2026, 3, 6), True),
        ]
        for rid, (no, name, start, end, deleted) in zip(IDS, rows, strict=True):
            Record.objects.create(
                id=rid,
                employee_no=no,
                employee_name=name,
                start_date=start,
                end_date=end,
                is_deleted=deleted,
            )

    # 보조 -------------------------------------------------------------
    def snapshot(self) -> dict[uuid.UUID, tuple[Any, ...]]:
        return {
            r.id: (r.employee_no, r.employee_name, r.start_date, r.end_date, r.is_deleted)
            for r in Record.objects.all()
        }

    def export(self) -> bytes:
        return write_export(RECORD_FORM, Record.objects.order_by("employee_no"), "PC-TEST-01", NOW)

    def backup(self, reason: str) -> Backup:
        return create_backup(reason, self.data_dir, "0.1.0", NOW)

    def edit(self, data: bytes, edit: Any) -> bytes:
        wb = load_workbook(io.BytesIO(data))
        edit(wb)
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    def set_cell(self, data: bytes, row: int, header: str, value: Any) -> bytes:
        def edit(wb: Workbook) -> None:
            ws = wb.worksheets[0]
            col = [c.value for c in ws[1]].index(header) + 1
            ws.cell(row=row, column=col, value=value)

        return self.edit(data, edit)

    def set_meta(self, data: bytes, key: str, value: Any) -> bytes:
        def edit(wb: Workbook) -> None:
            for row in wb["_meta"].iter_rows():
                if row[0].value == key:
                    row[1].value = value

        return self.edit(data, edit)

    def preview(self, data: bytes) -> tuple[ImportLog, Any]:
        sheet = read_import(data, RECORD_FORM)
        return preview_import(RECORD_FORM, sheet, FILE_NAME), sheet

    def apply(self, log: ImportLog, sheet: Any, resolutions: dict[int, str]) -> ImportLog:
        return apply_import(log, RECORD_FORM, sheet, resolutions, self.backup)


class RoundTripCases(ExcelCase):
    def test_round_trip_all_rows_restored_with_zero_diff(self) -> None:
        """T-17, AC-16.1, 검사 14: 내보내기 -> 삭제 -> 가져오기 후 차이 0."""
        before = self.snapshot()
        data = self.export()
        Record.objects.all().delete()
        log, sheet = self.preview(data)
        assert (log.rows_total, log.rows_added, log.rows_rejected) == (3, 3, 0)
        self.apply(log, sheet, {})
        assert self.snapshot() == before

    def test_untouched_file_changes_nothing(self) -> None:
        """T-17, AC-16.1: 고치지 않은 파일은 변화 없음이고 row_version·변경 출처도 그대로다."""
        before = list(Record.objects.order_by("id").values())
        log, sheet = self.preview(self.export())
        counts = (log.rows_added, log.rows_updated, log.rows_rejected, log.rows_conflict)
        assert (log.rows_total, counts) == (3, (0, 0, 0, 0))
        self.apply(log, sheet, {})
        assert list(Record.objects.order_by("id").values()) == before

    def test_only_edited_row_is_updated(self) -> None:
        """T-17, AC-16.1: 고친 행만 바뀐 행으로 세고 row_version 을 올린다."""
        log, sheet = self.preview(self.set_cell(self.export(), 2, "이름", "파일수정"))
        assert (log.rows_total, log.rows_updated) == (3, 1)
        self.apply(log, sheet, {})
        assert list(Record.objects.order_by("id").values_list("row_version", flat=True)) == [
            2,
            1,
            1,
        ]

    def test_export_formula_text_stored_as_string(self) -> None:
        """T-17, BR-27, NFR-07: = 로 시작하는 값은 '= 문자열로 저장된다."""
        ws = load_workbook(io.BytesIO(self.export())).worksheets[0]
        cell = ws.cell(row=3, column=[c.value for c in ws[1]].index("이름") + 1)
        assert cell.value == "'" + FORMULA_NAME
        assert cell.data_type == "s"

    def test_import_formula_cell_is_not_evaluated(self) -> None:
        """T-17, BR-27, NFR-07: 파일의 수식 셀은 계산하지 않고 문자열로 읽는다."""
        data = self.set_cell(self.export(), 2, "이름", "=1+1")
        sheet = read_import(data, RECORD_FORM)
        assert sheet.rows[0].values["employee_name"] == "=1+1"

    def test_export_has_meta_and_locked_headers(self) -> None:
        """T-17, AC-16.5: 첫 시트 머리글과 숨긴 _meta 시트."""
        wb = load_workbook(io.BytesIO(self.export()))
        headers = [c.value for c in wb.worksheets[0][1]]
        assert headers[:3] == ["id", "row_version", "updated_at"]
        assert wb.worksheets[0].title == "수강기록"
        meta = {r[0].value: r[1].value for r in wb["_meta"].iter_rows()}
        assert meta["form_name"] == "records"
        assert meta["form_version"] in (1, "1")
        assert meta["source_pc"] == "PC-TEST-01"
        assert wb["_meta"].sheet_state == "hidden"


def _read_yes_no(value: object) -> bool:
    if value not in ("예", "아니오"):
        raise ValueError("예 또는 아니오로 적으세요.")
    return value == "예"


CONVERTED_FORM = replace(
    RECORD_FORM,
    columns=(
        *RECORD_FORM.columns[:-1],
        Column("삭제", "is_deleted", lambda r: "예" if r.is_deleted else "아니오", _read_yes_no),
    ),
)


class ConvertedColumnCases(ExcelCase):
    """T-17, AC-16.1: 필드 값 그대로가 아닌 열(to_cell·from_cell)."""

    def converted(self) -> bytes:
        rows = Record.objects.order_by("employee_no")
        return write_export(CONVERTED_FORM, rows, "PC-TEST-01", NOW)

    def test_export_writes_converted_value(self) -> None:
        ws = load_workbook(io.BytesIO(self.converted())).worksheets[0]
        col = [c.value for c in ws[1]].index("삭제") + 1
        assert [ws.cell(row=n, column=col).value for n in (2, 3, 4)] == ["아니오", "아니오", "예"]

    def test_import_restores_field_value_and_sees_no_change(self) -> None:
        sheet = read_import(self.converted(), CONVERTED_FORM)
        assert [row.values["is_deleted"] for row in sheet.rows] == [False, False, True]
        log = preview_import(CONVERTED_FORM, sheet, FILE_NAME)
        assert (log.rows_total, log.rows_updated, log.rows_rejected) == (3, 0, 0)

    def test_unreadable_value_rejects_the_row(self) -> None:
        data = self.set_cell(self.converted(), 3, "삭제", "몰라요")
        log = preview_import(CONVERTED_FORM, read_import(data, CONVERTED_FORM), FILE_NAME)
        issue = ImportIssue.objects.get(import_log=log)
        assert (log.rows_rejected, issue.row_number) == (1, 3)
        assert "예 또는 아니오" in issue.message


class ConflictCases(ExcelCase):
    def prepare(self) -> bytes:
        data = self.export()
        record = Record.objects.get(id=IDS[0])
        record.row_version = 2
        write_record(record, {"employee_name": "DB수정"})
        return self.set_cell(data, 2, "이름", "파일수정")

    def test_both_sides_edited_is_conflict(self) -> None:
        """T-17, AC-16.4: 같은 id 를 양쪽에서 고치면 충돌 이슈."""
        log, _ = self.preview(self.prepare())
        assert log.rows_conflict == 1
        issue = ImportIssue.objects.get(import_log=log)
        assert (issue.kind, issue.record_id, issue.row_number) == ("conflict", IDS[0], 2)

    def test_conflict_default_keeps_db_value(self) -> None:
        """T-17, AC-16.4: 선택이 없으면 DB 값을 유지한다."""
        log, sheet = self.preview(self.prepare())
        self.apply(log, sheet, {})
        record = Record.objects.get(id=IDS[0])
        assert (record.employee_name, record.row_version) == ("DB수정", 2)

    def test_conflict_file_resolution_takes_file_value(self) -> None:
        """T-17, AC-16.4: file 선택이면 파일 값과 row_version 3."""
        log, sheet = self.preview(self.prepare())
        self.apply(log, sheet, {2: "file"})
        record = Record.objects.get(id=IDS[0])
        assert (record.employee_name, record.row_version) == ("파일수정", 3)


class RejectCases(ExcelCase):
    def rejected(self) -> tuple[ImportLog, Any]:
        data = self.set_cell(self.export(), 2, "종료일", date(2025, 1, 1))
        return self.preview(data)

    def test_end_before_start_row_is_rejected_with_br_id(self) -> None:
        """T-17, AC-16.2, BR-02: 종료일 < 시작일 행은 거부, 반영 안 됨."""
        log, sheet = self.rejected()
        assert log.rows_rejected == 1
        issue = ImportIssue.objects.get(import_log=log)
        assert (issue.kind, issue.br_id, issue.row_number) == ("rejected", "BR-02", 2)
        self.apply(log, sheet, {})
        assert Record.objects.get(id=IDS[0]).end_date == date(2026, 1, 9)

    def test_issue_workbook_lists_br_id_and_row_number(self) -> None:
        """T-17, AC-16.2: 오류 목록 엑셀에 BR ID 와 행 번호."""
        log, _ = self.rejected()
        ws = load_workbook(io.BytesIO(write_issues(log))).worksheets[0]
        assert [c.value for c in ws[1]] == ["행 번호", "id", "구분", "BR", "사유"]
        values = [c.value for c in ws[2]]
        assert "BR-02" in values
        assert 2 in [int(v) for v in values if str(v).isdigit()]


class VersionCases(ExcelCase):
    def test_other_form_version_is_rejected(self) -> None:
        """T-17, AC-16.5, BR-26: 다른 양식 버전은 거부."""
        data = self.set_meta(self.export(), "form_version", 2)
        with self.assertRaises(FormVersionMismatch):
            read_import(data, RECORD_FORM)

    def test_other_form_name_is_rejected(self) -> None:
        """T-17, AC-16.5, BR-26: 다른 양식 이름은 거부."""
        data = self.set_meta(self.export(), "form_name", "others")
        with self.assertRaises(FormVersionMismatch):
            read_import(data, RECORD_FORM)


class BackupCases(ExcelCase):
    def test_apply_makes_backup_and_records_source(self) -> None:
        """T-17, AC-16.6, AC-16.8, BR-25: 반영 전 백업, 출처에 파일명."""
        data = self.export()
        for row in (2, 3, 4):
            data = self.set_cell(data, row, "이름", "파일수정")
        log, sheet = self.preview(data)
        applied = self.apply(log, sheet, {})
        assert applied.backup_name
        assert Backup.objects.filter(file_name=applied.backup_name, reason="import").exists()
        assert (self.data_dir / "backups" / applied.backup_name).exists()
        sources = {r.updated_source for r in Record.objects.all()}
        assert sources == {"import:" + FILE_NAME}

    def test_only_latest_ten_backups_are_kept(self) -> None:
        """T-17, AC-15.7: 11번 만들면 10개만 남는다."""
        names = [
            create_backup("manual", self.data_dir, "0.1.0", NOW + timedelta(seconds=i)).file_name
            for i in range(11)
        ]
        assert Backup.objects.count() == 10
        assert not (self.data_dir / "backups" / names[0]).exists()
        assert (self.data_dir / "backups" / names[10]).exists()
        assert len(list((self.data_dir / "backups").iterdir())) == 10

    def test_apply_twice_violates_br27(self) -> None:
        """T-17, BR-27: 이미 반영된 log 는 다시 반영할 수 없다."""
        log, sheet = self.preview(self.export())
        applied = self.apply(log, sheet, {})
        with self.assertRaises(BusinessRuleViolation) as caught:
            self.apply(applied, sheet, {})
        assert caught.exception.br_id == "BR-27"


class FilenameCases(ExcelCase):
    def test_export_filename_format(self) -> None:
        """T-17, AC-16.7: 화면명_v양식버전_날짜.xlsx."""
        assert export_filename(RECORD_FORM, date(2027, 1, 4)) == FILE_NAME

    def test_export_view_sets_download_name(self) -> None:
        """T-17, AC-16.7, API-C09: 내보내기 응답의 파일명."""
        response = export_view(RECORD_FORM)(RequestFactory().get("/export"))
        disposition = response["Content-Disposition"]
        prefix = "수강기록_v1_"
        assert response.status_code == 200
        assert prefix in disposition or quote(prefix) in disposition
        assert ".xlsx" in disposition


class ApiCases(ExcelCase):
    def upload(self, client: APIClient, data: bytes) -> Any:
        file = SimpleUploadedFile(FILE_NAME, data, content_type=XLSX)
        payload = {"file": file, "form": "records"}
        return client.post("/api/v1/core/imports", payload, format="multipart")

    def test_upload_apply_and_issue_download(self) -> None:
        """T-17, API-C06~C08, BR-27: 업로드 201, 반영 200, 재반영 422, 오류 목록 200."""
        client = APIClient()
        data = self.export()
        Record.objects.all().delete()
        created = self.upload(client, data)
        assert created.status_code == 201
        body = created.json()
        assert (body["rows_total"], body["rows_added"], body["status"]) == (3, 3, "preview")
        url = f"/api/v1/core/imports/{body['id']}"
        done = client.post(f"{url}/apply", {}, format="json")
        assert done.status_code == 200
        assert done.json()["status"] == "applied"
        assert Record.objects.count() == 3
        again = client.post(f"{url}/apply", {}, format="json")
        assert again.status_code == 422
        assert again.json()["br_id"] == "BR-27"
        issues = client.get(f"{url}/issues.xlsx")
        assert issues.status_code == 200
        assert issues["Content-Type"].startswith(XLSX)

    def test_upload_other_version_is_409(self) -> None:
        """T-17, AC-16.5, 7-cli-spec §7 오류 표: 버전 다른 파일은 409 form_version_mismatch."""
        data = self.set_meta(self.export(), "form_version", 2)
        response = self.upload(APIClient(), data)
        assert response.status_code == 409
        assert response.json()["code"] == "form_version_mismatch"


CSRF_SECRET = "a" * 32


class UploadRuleCases(ExcelCase):
    """7-cli-spec §7 공통 규칙: xlsx만, 20MB 상한(설정 가능), xlsm 거부, CSRF."""

    def upload_as(self, client: APIClient, data: bytes, name: str = FILE_NAME) -> Any:
        file = SimpleUploadedFile(name, data, content_type=XLSX)
        return client.post("/api/v1/core/imports", {"file": file, "form": "records"})

    def with_macro(self, data: bytes) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename))
            dst.writestr("xl/vbaProject.bin", b"\x00macro")
        return out.getvalue()

    def test_upload_over_size_limit_is_400(self) -> None:
        """T-17, API-C06, 7-cli-spec §7: 상한을 넘는 파일은 400 validation_error."""
        with override_settings(EXCEL_UPLOAD_MAX_BYTES=100):
            response = self.upload_as(APIClient(), self.export())
        assert response.status_code == 400
        assert response.json()["code"] == "validation_error"
        assert "file" in response.json()["fields"]
        assert ImportLog.objects.count() == 0

    def test_default_size_limit_is_20mb(self) -> None:
        """T-17, 7-cli-spec §7: 기본 상한 20MB."""
        from django.conf import settings

        assert settings.EXCEL_UPLOAD_MAX_BYTES == 20 * 1024 * 1024

    def test_xlsm_extension_is_400(self) -> None:
        """T-17, 7-cli-spec §7: xlsm 확장자는 거부."""
        response = self.upload_as(APIClient(), self.export(), "수강기록.xlsm")
        assert response.status_code == 400
        assert response.json()["code"] == "validation_error"

    def test_macro_inside_xlsx_is_400(self) -> None:
        """T-17, 7-cli-spec §7: 이름이 xlsx여도 매크로(vbaProject.bin)가 들었으면 거부."""
        response = self.upload_as(APIClient(), self.with_macro(self.export()))
        assert response.status_code == 400
        assert ImportLog.objects.count() == 0

    def test_upload_without_csrf_token_is_403(self) -> None:
        """T-17, 7-cli-spec §7: 상태를 바꾸는 요청은 CSRF 토큰이 필요하다."""
        response = self.upload_as(APIClient(enforce_csrf_checks=True), self.export())
        assert response.status_code == 403
        assert set(response.json()) >= {"code", "message"}
        assert ImportLog.objects.count() == 0

    def test_upload_with_csrf_token_is_201(self) -> None:
        """T-17, 7-cli-spec §7: 쿠키와 같은 토큰을 헤더로 보내면 통과."""
        client = APIClient(enforce_csrf_checks=True)
        client.cookies["csrftoken"] = CSRF_SECRET
        client.credentials(HTTP_X_CSRFTOKEN=CSRF_SECRET)
        assert self.upload_as(client, self.export()).status_code == 201

    def test_apply_without_csrf_token_is_403(self) -> None:
        """T-17, API-C07, 7-cli-spec §7: 반영도 CSRF 토큰이 필요하다."""
        created = self.upload_as(APIClient(), self.export()).json()
        client = APIClient(enforce_csrf_checks=True)
        response = client.post(f"/api/v1/core/imports/{created['id']}/apply", {}, format="json")
        assert response.status_code == 403
        assert ImportLog.objects.get(id=created["id"]).status == "preview"
