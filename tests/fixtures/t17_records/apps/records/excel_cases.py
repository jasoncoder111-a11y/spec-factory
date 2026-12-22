"""T-17 엑셀 교환 시험 (Django TestCase). 관련: F-16, AC-16.1~16.8, BR-02, BR-25~27, NFR-07.

pytest 가 줍지 않도록 test_ 로 시작하지 않는다.
실행: manage.py test apps.records.excel_cases. 값은 모두 지어낸 고정값이다.
"""

import io
import tempfile
import uuid
import zipfile
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import quote

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient

from apps.core.domain import (
    BackupFailed,
    BusinessRuleViolation,
    Column,
    ConflictChanged,
    ConflictChoices,
    FormVersionMismatch,
    PcIdentity,
    UnreadableFile,
    export_filename,
)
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
PC_NAMESPACE = uuid.UUID("00000000-0000-4000-8000-0000000000ff")


def pc_of(name: str) -> PcIdentity:
    """이름마다 정해진 설치 ID 를 가진 PC (G2-01, K-07). 이름이 비면 설치 ID 를 모르는 PC."""
    return PcIdentity(str(uuid.uuid5(PC_NAMESPACE, name)) if name else "", name)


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

    def export(self, pc: str = "PC-TEST-01") -> bytes:
        rows = Record.objects.order_by("employee_no")
        return write_export(RECORD_FORM, rows, pc_of(pc), NOW)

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

    def preview(self, data: bytes, name: str = FILE_NAME) -> tuple[ImportLog, Any]:
        sheet = read_import(data, RECORD_FORM)
        return preview_import(RECORD_FORM, sheet, name), sheet

    def apply(self, log: ImportLog, sheet: Any, resolutions: dict[int, str]) -> ImportLog:
        return apply_import(log, RECORD_FORM, sheet, ConflictChoices(resolutions), self.backup)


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
        assert meta["source_pc"] == pc_of("PC-TEST-01").id
        assert meta["source_pc_name"] == "PC-TEST-01"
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
        return write_export(CONVERTED_FORM, rows, pc_of("PC-TEST-01"), NOW)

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


class SameVersionCases(ExcelCase):
    """T-17, AC-16.4, SC-06.6: 버전이 같고 값이 다른 행. 두 PC 를 DB 상태를 바꿔 흉내 낸다."""

    FILE_AT = datetime(2027, 1, 4, 1, 2, 3, 123456, tzinfo=UTC)
    HERE_AT = FILE_AT + timedelta(hours=1)

    def set_row(self, name: str, at: datetime, source: str = "manual") -> None:
        # update() 는 auto_now 를 거치지 않아 updated_at 을 정한 값으로 둘 수 있다.
        Record.objects.filter(id=IDS[0]).update(
            employee_name=name, row_version=2, updated_at=at, updated_source=source
        )

    def from_other_pc(self, here_source: str) -> bytes:
        """PC A 가 고친 버전 2 파일을 만들고, DB 는 PC B 의 버전 2 상태로 둔다."""
        self.set_row("A수정", self.FILE_AT)
        data = self.export()
        self.set_row("B값", self.HERE_AT, here_source)
        return data

    def counts(self, log: ImportLog) -> tuple[int, int, int]:
        return log.rows_updated, log.rows_conflict, log.rows_rejected

    def row(self) -> tuple[str, int, str]:
        record = Record.objects.get(id=IDS[0])
        return record.employee_name, record.row_version, record.updated_source

    def test_file_of_this_db_edited_in_excel_is_update(self) -> None:
        """규칙 1: 이 DB 가 내보낸 파일을 엑셀에서 고쳤으면 직접 입력 행도 갱신한다."""
        self.set_row("B값", self.HERE_AT)
        log, sheet = self.preview(self.set_cell(self.export(), 2, "이름", "엑셀수정"))
        assert self.counts(log) == (1, 0, 0)
        self.apply(log, sheet, {})
        assert self.row() == ("엑셀수정", 3, "import:" + FILE_NAME)

    def test_both_pcs_edited_once_is_conflict_and_keeps_mine(self) -> None:
        """규칙 3: 양쪽에서 한 번씩 고치면 충돌이고, 고르지 않으면 내 값이 남는다."""
        log, sheet = self.preview(self.from_other_pc("manual"))
        assert self.counts(log) == (0, 1, 0)
        issue = ImportIssue.objects.get(import_log=log)
        assert (issue.kind, issue.record_id, issue.row_number) == ("conflict", IDS[0], 2)
        self.apply(log, sheet, {})
        assert self.row() == ("B값", 2, "manual")

    def test_conflict_choice_decides_the_value(self) -> None:
        """규칙 3, AC-16.4: file 이면 파일 값, mine 이면 내 값이고 선택을 기록한다."""
        data = self.from_other_pc("manual")
        expected = {
            "mine": ("B값", 2, "manual"),
            "file": ("A수정", 3, "import:" + FILE_NAME),
        }
        for choice, row in expected.items():
            with self.subTest(choice=choice):
                log, sheet = self.preview(data)
                self.apply(log, sheet, {2: choice})
                assert self.row() == row
                assert ImportIssue.objects.get(import_log=log).resolution == choice

    def test_missing_or_broken_updated_at_is_conflict_not_reject(self) -> None:
        """규칙 3: updated_at 이 비거나 깨져도 행을 거부하지 않고 충돌로 묻는다."""
        self.set_row("B값", self.HERE_AT)
        edited = self.set_cell(self.export(), 2, "이름", "엑셀수정")
        for broken in ("", "어제쯤", "#VALUE!", True, 7):
            with self.subTest(broken=broken):
                log, sheet = self.preview(self.set_cell(edited, 2, "updated_at", broken))
                assert self.counts(log) == (0, 1, 0)
                self.apply(log, sheet, {})
                assert self.row() == ("B값", 2, "manual")

    def test_same_values_with_other_updated_at_is_unchanged(self) -> None:
        """AC-16.1: 값이 같으면 시각이 달라도 변화 없음이다."""
        data = self.from_other_pc("manual")
        self.set_row("A수정", self.HERE_AT)
        log, _ = self.preview(data)
        assert self.counts(log) == (0, 0, 0)

    def test_excel_rounding_is_the_same_time(self) -> None:
        """허용 오차 안: 저장을 되풀이해 밀리초 아래가 반올림돼도 이 DB 의 상태로 본다."""
        for micro in (0, 1, 499, 500, 501, 123456, 999499, 999500, 999999):
            with self.subTest(micro=micro):
                self.set_row("B값", self.HERE_AT.replace(microsecond=micro))
                data = self.set_cell(self.export(), 2, "이름", "엑셀수정")
                log, _ = self.preview(self.edit(data, lambda wb: None))
                assert self.counts(log) == (1, 0, 0)

    def test_edit_a_few_milliseconds_apart_is_conflict(self) -> None:
        """허용 오차 밖: 몇 밀리초 차이라도 다른 수정이면 충돌이다."""
        for gap in (timedelta(milliseconds=-3), timedelta(milliseconds=3)):
            with self.subTest(gap=gap):
                self.set_row("A수정", self.FILE_AT)
                data = self.export()
                self.set_row("B값", self.FILE_AT + gap)
                log, _ = self.preview(data)
                assert self.counts(log) == (0, 1, 0)


class OtherPcCase(ExcelCase):
    """다른 PC 의 파일을 만들어 가져오는 보조 (T-21, AC-16.4).

    DB 는 PC B 의 것이다. 다른 PC 의 파일은 행을 잠시 그 PC 의 상태로 바꿔 만든다.
    """

    def file_of(self, pc: str, name: str, version: int, row: int = 0) -> bytes:
        rows = Record.objects.filter(id=IDS[row])
        before = rows.values("employee_name", "row_version", "updated_at").get()
        at = NOW + timedelta(hours=version)
        rows.update(employee_name=name, row_version=version, updated_at=at)
        data = self.export(pc)
        rows.update(**before)
        return data

    def receive(self, data: bytes, name: str) -> None:
        log, sheet = self.preview(data, name)
        self.apply(log, sheet, dict.fromkeys((2, 3, 4), "file"))

    def row(self, row: int = 0) -> tuple[str, int, str]:
        record = Record.objects.get(id=IDS[row])
        return record.employee_name, record.row_version, record.updated_source

    def assert_conflict(self, data: bytes, name: str = "새파일.xlsx") -> None:
        """미리보기는 충돌이고, 고르지 않고 반영하면 행이 그대로다."""
        before = self.row()
        log, sheet = self.preview(data, name)
        assert (log.rows_updated, log.rows_conflict, log.rows_rejected) == (0, 1, 0)
        self.apply(log, sheet, {})
        assert self.row() == before


class ReceivedRowCases(OtherPcCase):
    """T-21, AC-16.4, SC-06.6: 규칙 2. 파일과 같은 PC 에서 받은 행만 묻지 않고 갱신한다."""

    def test_next_file_from_same_pc_is_update(self) -> None:
        """A 에게서 받은 뒤 A 의 새 파일은 updated_at 이 비어도 충돌 없이 갱신한다."""
        self.receive(self.file_of("PC-A", "A수정1", 1), "a1.xlsx")
        assert self.row() == ("A수정1", 2, "import:a1.xlsx")
        data = self.set_cell(self.file_of("PC-A", "A수정2", 2), 2, "updated_at", "")
        log, sheet = self.preview(data, "a2.xlsx")
        assert (log.rows_updated, log.rows_conflict, log.rows_rejected) == (1, 0, 0)
        self.apply(log, sheet, {})
        assert self.row() == ("A수정2", 3, "import:a2.xlsx")

    def test_own_file_reimported_then_other_pc_is_conflict(self) -> None:
        """B 가 자기 파일을 엑셀에서 고쳐 가져온 행은 A 의 파일로 덮지 않는다."""
        own = self.set_cell(self.export("PC-B"), 2, "이름", "B엑셀수정")
        self.receive(own, "b.xlsx")
        assert self.row() == ("B엑셀수정", 2, "import:b.xlsx")
        self.assert_conflict(self.file_of("PC-A", "A수정", 2))

    def test_row_from_third_pc_is_conflict(self) -> None:
        """C 에게서 받은 행은 A 의 같은 버전 파일로 덮지 않는다."""
        self.receive(self.file_of("PC-C", "C수정", 1), "c.xlsx")
        assert self.row() == ("C수정", 2, "import:c.xlsx")
        self.assert_conflict(self.file_of("PC-A", "A수정", 2))

    def test_same_file_name_from_two_pcs_is_conflict(self) -> None:
        """이름이 같은 파일을 A·C 에게서 받았으면 누구의 행인지 몰라 충돌이다."""
        self.receive(self.file_of("PC-C", "C수정", 1), FILE_NAME)
        self.receive(self.export("PC-A"), FILE_NAME)
        assert self.row() == ("C수정", 2, "import:" + FILE_NAME)
        self.assert_conflict(self.file_of("PC-A", "A수정", 2), FILE_NAME)

    def test_source_without_applied_log_is_conflict(self) -> None:
        """기록이 없거나 미리보기만 한 파일이면 충돌이다."""
        Record.objects.filter(id=IDS[0]).update(updated_source="import:a.xlsx", row_version=2)
        data = self.file_of("PC-A", "A수정", 2)
        self.assert_conflict(data)
        self.preview(data, "a.xlsx")
        self.assert_conflict(data)

    def test_empty_source_pc_is_conflict(self) -> None:
        """source_pc 가 비면 같은 PC 인지 알 수 없어 충돌이다."""
        self.receive(self.file_of("", "누군가", 1), "x.xlsx")
        assert self.row() == ("누군가", 2, "import:x.xlsx")
        for pc in ("", "PC-A"):
            with self.subTest(pc=pc):
                self.assert_conflict(self.file_of(pc, "A수정", 2))

    def test_apply_decides_every_row_as_previewed(self) -> None:
        """같은 이름의 파일을 다시 받아도 앞 행의 반영이 뒤 행의 판정을 바꾸지 않는다."""
        self.receive(self.file_of("PC-C", "C수정", 1, row=1), "c.xlsx")
        for row in (0, 2):
            self.receive(self.file_of("PC-A", "A수정1", 1, row=row), FILE_NAME)
        data = self.file_of("PC-A", "A수정2", 2)
        for line in (3, 4):
            data = self.set_cell(data, line, "이름", "A수정2")
            data = self.set_cell(data, line, "updated_at", "")
        log, sheet = self.preview(data)
        assert (log.rows_updated, log.rows_conflict, log.rows_rejected) == (2, 1, 0)
        self.apply(log, sheet, {})
        assert [self.row(n)[:2] for n in (0, 1, 2)] == [("A수정2", 3), ("C수정", 2), ("A수정2", 3)]

    def test_import_history_is_read_once_per_file(self) -> None:
        """가져오기 기록은 행 수와 관계없이 파일마다 한 번만 조회한다."""
        with CaptureQueriesContext(connection) as seen:
            self.preview(self.export("PC-A"))
        reads = [q for q in seen if q["sql"].startswith("SELECT") and "core_import_log" in q["sql"]]
        assert len(reads) == 1


class NewerFileCases(OtherPcCase):
    """T-21, AC-16.4: 파일의 버전이 더 큰 행과, 새로 받은 행의 버전."""

    def receive_new(self, version: int) -> None:
        """PC A 의 행을 새 행으로 받는다."""
        data = self.file_of("PC-A", "A새값", version)
        Record.objects.filter(id=IDS[0]).delete()
        log, sheet = self.preview(data, "a-new.xlsx")
        assert log.rows_added == 1
        self.apply(log, sheet, {})

    def test_row_edited_only_on_the_other_pc_is_conflict(self) -> None:
        """거부하지 않고 묻는다. 고르지 않으면 내 값이 남고 사유가 남는다."""
        data = self.file_of("PC-A", "A수정", 4)
        self.assert_conflict(data)
        issue = ImportIssue.objects.get()
        assert (issue.kind, issue.resolution) == ("conflict", "mine")
        assert "DB 보다 큽니다" in issue.message

    def test_choosing_the_newer_file_goes_above_its_version(self) -> None:
        """file 을 고르면 버전이 파일보다 커져, 같은 PC 의 옛 파일이 새 값을 덮지 못한다."""
        old = self.file_of("PC-A", "A옛값", 2)
        self.receive(self.file_of("PC-A", "A수정", 4), "a4.xlsx")
        assert self.row() == ("A수정", 5, "import:a4.xlsx")
        self.assert_conflict(old)

    def test_newer_file_with_same_values_is_unchanged(self) -> None:
        """고를 값이 없으면 묻지 않는다."""
        before = self.row()
        data = self.file_of("PC-A", before[0], 4)
        log, sheet = self.preview(data)
        assert (log.rows_updated, log.rows_conflict, log.rows_rejected) == (0, 0, 0)
        self.apply(log, sheet, {2: "file"})
        assert self.row() == before

    def test_old_file_does_not_overwrite_a_new_row(self) -> None:
        """새로 받은 행은 파일의 버전을 이어받아, 같은 PC 의 옛 파일과 충돌한다."""
        old = self.file_of("PC-A", "A옛값", 1)
        self.receive_new(5)
        assert self.row() == ("A새값", 5, "import:a-new.xlsx")
        self.assert_conflict(old)

    def test_next_file_after_a_new_row_is_conflict_until_chosen(self) -> None:
        """새로 받은 뒤 상대 PC 가 더 고친 파일은 고를 수 있다."""
        self.receive_new(5)
        self.receive(self.file_of("PC-A", "A다음값", 6), "a6.xlsx")
        assert self.row() == ("A다음값", 7, "import:a6.xlsx")

    def test_row_version_missing_or_too_big_is_rejected(self) -> None:
        """버전이 없는 기존 행과 DB 에 담지 못할 버전은 기존 행이든 새 행이든 거부한다."""
        edited = self.set_cell(self.export(), 2, "이름", "엑셀수정")
        big = self.set_cell(edited, 2, "row_version", 10**30)
        for data in (self.set_cell(edited, 2, "row_version", ""), big):
            log, _ = self.preview(data)
            assert (log.rows_conflict, log.rows_rejected) == (0, 1)
        Record.objects.filter(id=IDS[0]).delete()
        log, sheet = self.preview(big)
        assert (log.rows_added, log.rows_rejected) == (0, 1)
        self.apply(log, sheet, {})
        assert not Record.objects.filter(id=IDS[0]).exists()

    def test_row_added_by_hand_starts_at_version_one(self) -> None:
        """엑셀에서 손으로 추가해 id·버전이 빈 행은 버전 1 이다."""
        data = self.set_cell(self.export(), 2, "id", "")
        data = self.set_cell(data, 2, "row_version", "")
        Record.objects.filter(id=IDS[0]).delete()
        self.receive(data, "hand.xlsx")
        assert Record.objects.get(employee_no="E001").row_version == 1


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


class SafeImportCases(ExcelCase):
    """배포 전 보안 점검에서 재현한 결함 (2026-12-20)."""

    def rewrite(self, data: bytes, name: str, change: Any) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", 8) as dst:
            for item in src.namelist():
                body = src.read(item)
                dst.writestr(item, change(body) if item == name else body)
        return out.getvalue()

    def test_wrong_cell_type_rejects_only_that_row(self) -> None:
        """AC-16.2: 날짜 칸의 숫자·시각은 그 행만 거부하고 열 이름을 알린다."""

        def plain(wb: Workbook) -> None:
            # 날짜 서식이 남으면 openpyxl 이 숫자를 날짜로 바꿔 읽는다
            ws = wb.worksheets[0]
            column = [c.value for c in ws[1]].index("시작일") + 1
            ws.cell(2, column).number_format = "General"

        for value in (20260105, 2026.5, time(9, 30), True):
            with self.subTest(value=value):
                data = self.edit(self.export(), plain)
                log, _ = self.preview(self.set_cell(data, 2, "시작일", value))
                assert (log.rows_total, log.rows_rejected) == (3, 1)
                assert "시작일" in ImportIssue.objects.get(import_log=log).message

    def test_damaged_workbook_is_unreadable_not_a_crash(self) -> None:
        """API-C06: 안쪽이 깨진 xlsx 도 400 으로 거부한다."""
        good = self.export()
        sheet = "xl/worksheets/sheet1.xml"
        corrupt = bytearray(good)
        start = good.find(sheet.encode())
        for at in range(start + 30, start + 60):
            corrupt[at] ^= 0xFF
        broken = {
            "잘린 시트": self.rewrite(good, sheet, lambda b: b[: len(b) // 2]),
            "깨진 목차": self.rewrite(good, "xl/workbook.xml", lambda b: b"<a"),
            "깨진 압축": bytes(corrupt),
            "zip 아님": b"hello",
        }
        for label, data in broken.items():
            with self.subTest(label=label):
                with self.assertRaises(UnreadableFile):
                    read_import(data, RECORD_FORM)
                file = SimpleUploadedFile(FILE_NAME, data, content_type=XLSX)
                payload = {"file": file, "form": "records"}
                response = APIClient().post("/api/v1/core/imports", payload, format="multipart")
                assert response.status_code == 400
        assert ImportLog.objects.count() == 0

    def test_far_cells_and_huge_contents_are_refused(self) -> None:
        """작은 파일이 빈 칸이나 압축 푼 크기로 메모리를 다 쓰지 못한다."""

        def far_row(wb: Workbook) -> None:
            wb.worksheets[0].cell(1_048_576, 1, "x")

        with self.assertRaises(UnreadableFile) as caught:
            read_import(self.edit(self.export(), far_row), RECORD_FORM)
        assert "행" in str(caught.exception)
        padded = self.rewrite(
            self.export(), "xl/worksheets/sheet1.xml", lambda b: b + b" " * (70 * 1024 * 1024)
        )
        assert len(padded) < 1024 * 1024
        with self.assertRaises(UnreadableFile):
            read_import(padded, RECORD_FORM)

    def test_far_column_does_not_hide_the_rows(self) -> None:
        """양식 밖의 먼 열과 _meta 의 먼 행은 읽지 않는다."""

        def far(wb: Workbook) -> None:
            wb.worksheets[0].cell(2, 16_384, "x")
            wb["_meta"].cell(1_048_576, 1, "x")

        log, _ = self.preview(self.edit(self.export(), far))
        assert (log.rows_total, log.rows_rejected) == (3, 0)

    def conflict(self) -> tuple[ImportLog, Any]:
        data = self.set_cell(self.export(), 2, "이름", "파일수정")
        Record.objects.filter(id=IDS[0]).update(employee_name="DB수정", row_version=2)
        return self.preview(data)

    def test_value_changed_after_the_conflict_screen_is_kept(self) -> None:
        """AC-16.4: 화면에서 본 버전과 다르면 반영하지 않고 백업도 만들지 않는다."""
        log, sheet = self.conflict()
        Record.objects.filter(id=IDS[0]).update(employee_name="나중 수정", row_version=3)
        with self.assertRaises(ConflictChanged) as caught:
            apply_import(log, RECORD_FORM, sheet, ConflictChoices({2: "file"}, {2: 2}), self.backup)
        assert caught.exception.row_numbers == (2,)
        assert Record.objects.get(id=IDS[0]).employee_name == "나중 수정"
        assert Backup.objects.count() == 0
        log.refresh_from_db()
        assert log.status == "preview"
        apply_import(log, RECORD_FORM, sheet, ConflictChoices({2: "file"}, {2: 3}), self.backup)
        assert Record.objects.get(id=IDS[0]).employee_name == "파일수정"

    def test_value_changed_during_the_backup_is_kept(self) -> None:
        """백업하는 사이에 바뀌어도 덮지 않고 모두 되돌린다."""
        log, sheet = self.conflict()

        def late(reason: str) -> Backup:
            Record.objects.filter(id=IDS[0]).update(employee_name="나중 수정", row_version=3)
            return self.backup(reason)

        with self.assertRaises(ConflictChanged):
            apply_import(log, RECORD_FORM, sheet, ConflictChoices({2: "file"}, {2: 2}), late)
        assert Record.objects.get(id=IDS[0]).employee_name == "나중 수정"
        log.refresh_from_db()
        assert log.status == "preview"

    def test_keeping_mine_does_not_need_the_same_version(self) -> None:
        log, sheet = self.conflict()
        Record.objects.filter(id=IDS[0]).update(employee_name="나중 수정", row_version=3)
        apply_import(log, RECORD_FORM, sheet, ConflictChoices({2: "mine"}, {2: 2}), self.backup)
        assert Record.objects.get(id=IDS[0]).employee_name == "나중 수정"

    def test_stale_log_cannot_apply_twice(self) -> None:
        """BR-27: 두 요청이 함께 preview 를 읽었어도 한 번만 반영한다."""
        log, sheet = self.conflict()
        stale = ImportLog.objects.get(pk=log.pk)
        self.apply(log, sheet, {2: "file"})
        backups = Backup.objects.count()
        with self.assertRaises(BusinessRuleViolation) as caught:
            self.apply(stale, sheet, {2: "file"})
        assert caught.exception.br_id == "BR-27"
        assert Record.objects.get(id=IDS[0]).row_version == 3
        assert Backup.objects.count() == backups

    def test_second_request_during_the_backup_applies_once(self) -> None:
        log, sheet = self.conflict()
        other = ImportLog.objects.get(pk=log.pk)

        def overlapped(reason: str) -> Backup:
            self.apply(other, sheet, {2: "file"})
            return self.backup(reason)

        with self.assertRaises(BusinessRuleViolation):
            apply_import(log, RECORD_FORM, sheet, ConflictChoices({2: "file"}), overlapped)
        assert Record.objects.get(id=IDS[0]).row_version == 3

    def test_failed_backup_stops_the_import(self) -> None:
        """BR-25: 백업을 쓰지 못하면 반영하지 않고 쓰다 만 파일을 남기지 않는다."""
        log, sheet = self.conflict()

        def full(path: Path, data: bytes) -> int:
            with path.open("wb") as out:
                out.write(data[:10])
            raise OSError(28, "No space left on device")

        with mock.patch.object(Path, "write_bytes", full), self.assertRaises(BackupFailed):
            self.apply(log, sheet, {2: "file"})
        assert Record.objects.get(id=IDS[0]).employee_name == "DB수정"
        assert list((self.data_dir / "backups").iterdir()) == []
        log.refresh_from_db()
        assert log.status == "preview"

    def test_many_conflict_choices_fit_in_one_form(self) -> None:
        """행 상한만큼의 선택을 한 번에 보낼 수 있다."""
        from django.http import QueryDict

        body = "&".join(f"choice-{n}=mine" for n in range(50_000))
        assert len(QueryDict(body)) == 50_000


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


NEW_IDS = [uuid.UUID(f"00000000-0000-4000-8000-0000000001{n}0") for n in (1, 2)]
NEW_KEY = (("사번", "E900"), ("이름", "새사람"), ("시작일", date(2026, 5, 4)))
NAME_LIMIT = 255 - len("import:")


class PreviewMatchesApplyCases(ExcelCase):
    """B20261221084755-03 A04-01: 미리보기와 반영이 같은 결과이고 반영 때 거부도 남긴다."""

    def new_rows(self, lines: tuple[int, ...]) -> bytes:
        """내보낸 파일의 행들을 같은 사번·시작일의 새 행으로 바꾼다."""
        data = self.export()
        for line, new_id in zip(lines, NEW_IDS, strict=False):
            cells = (("id", str(new_id)), ("row_version", ""), ("updated_at", ""), *NEW_KEY)
            for header, value in (*cells, ("종료일", date(2026, 5, 8))):
                data = self.set_cell(data, line, header, value)
        return data

    def issues(self, log: ImportLog) -> list[tuple[int, str, str]]:
        rows = ImportIssue.objects.filter(import_log=log).order_by("row_number")
        return list(rows.values_list("row_number", "kind", "br_id"))

    def test_preview_rejects_the_later_duplicate_row(self) -> None:
        """B20261221084755-03, A04-01, BR-03: 같은 파일의 뒤 행이 앞 행과 키가 겹치면 거부다."""
        log, _ = self.preview(self.new_rows((2, 3)))
        assert (log.rows_added, log.rows_rejected) == (1, 1)
        assert self.issues(log) == [(3, "rejected", "BR-03")]
        assert not Record.objects.filter(employee_no="E900").exists()

    def test_apply_after_duplicate_preview_adds_only_the_first_row(self) -> None:
        """B20261221084755-03, A04-01, BR-03: 반영하면 앞의 행만 들어간다."""
        log, sheet = self.preview(self.new_rows((2, 3)))
        self.apply(log, sheet, {})
        added = Record.objects.filter(employee_no="E900")
        assert list(added.values_list("id", flat=True)) == [NEW_IDS[0]]

    def test_row_rejected_at_apply_time_is_recorded_not_dropped(self) -> None:
        """B20261221084755-03, A04-01, BR-03, API-C07: 미리보기 뒤 키가 생기면 반영 때 거부 기록."""
        log, sheet = self.preview(self.new_rows((2,)))
        assert self.issues(log) == []
        # 미리보기와 반영 사이에 다른 입력이 같은 사번·시작일을 먼저 넣었다.
        Record.objects.create(
            employee_no="E900",
            employee_name="먼저",
            start_date=date(2026, 5, 4),
            end_date=date(2026, 5, 4),
        )
        applied = self.apply(log, sheet, {})
        assert self.issues(log) == [(2, "rejected", "BR-03")]
        assert (applied.rows_added, applied.rows_rejected) == (0, 1)
        assert Record.objects.filter(employee_no="E900").count() == 1


class QuotePrefixRoundTripCases(ExcelCase):
    """B20261221084755-03 A04-02: 앞에 '= 가 붙은 값은 왕복에서 변하지 않는다."""

    NAME = "'=주의"

    def test_exported_value_is_not_an_update_on_reimport(self) -> None:
        """B20261221084755-03, A04-02, BR-27: 고치지 않은 파일은 바뀐 행이 없다."""
        Record.objects.filter(id=IDS[0]).update(employee_name=self.NAME)
        log, _ = self.preview(self.export())
        counts = (log.rows_added, log.rows_updated, log.rows_rejected, log.rows_conflict)
        assert counts == (0, 0, 0, 0)

    def test_exported_value_survives_apply_unchanged(self) -> None:
        """B20261221084755-03, A04-02: 반영해도 값이 그대로고 버전이 오르지 않는다."""
        Record.objects.filter(id=IDS[0]).update(employee_name=self.NAME)
        before = Record.objects.filter(id=IDS[0]).values().get()
        log, sheet = self.preview(self.export())
        self.apply(log, sheet, {})
        assert Record.objects.filter(id=IDS[0]).values().get() == before


class StoredFileCases(ExcelCase):
    """B20261221084755-03 A04-03: 보관한 파일이 없거나 깨졌어도 반영 API 는 500 이 아니다."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient(raise_request_exception=False)

    def uploaded(self) -> str:
        file = SimpleUploadedFile(FILE_NAME, self.export(), content_type=XLSX)
        body = self.api.post("/api/v1/core/imports", {"file": file, "form": "records"}).json()
        return str(body["id"])

    def post_apply(self, log_id: str) -> Any:
        return self.api.post(f"/api/v1/core/imports/{log_id}/apply", {}, format="json")

    def test_corrupt_stored_file_is_400_validation_error(self) -> None:
        """B20261221084755-03, A04-03, API-C07: 깨진 보관 파일이면 400 validation_error."""
        log_id = self.uploaded()
        (self.data_dir / "imports" / f"{log_id}.xlsx").write_bytes(b"not a zip")
        response = self.post_apply(log_id)
        assert (response.status_code, response.json()["code"]) == (400, "validation_error")
        assert ImportLog.objects.get(id=log_id).status == ImportLog.Status.PREVIEW

    def test_applied_log_is_422_br27_without_reading_the_file(self) -> None:
        """B20261221084755-03, A04-03, BR-27, API-C07: 반영된 기록은 파일을 읽기 전에 422 BR-27."""
        log_id = self.uploaded()
        assert self.post_apply(log_id).status_code == 200
        (self.data_dir / "imports" / f"{log_id}.xlsx").unlink()
        response = self.post_apply(log_id)
        assert (response.status_code, response.json()["br_id"]) == (422, "BR-27")


class FileNameLengthCases(ExcelCase):
    """B20261221084755-03 A03-04: updated_source 는 'import:' + 파일명이라 파일명은 248자까지다."""

    def upload_named(self, length: int) -> Any:
        name = "가" * (length - len(".xlsx")) + ".xlsx"
        file = SimpleUploadedFile(name, self.export(), content_type=XLSX)
        return APIClient().post("/api/v1/core/imports", {"file": file, "form": "records"})

    def test_api_rejects_name_over_the_limit(self) -> None:
        """B20261221084755-03, A03-04, API-C06: 249자 파일명은 400 validation_error."""
        response = self.upload_named(NAME_LIMIT + 1)
        assert (response.status_code, response.json()["code"]) == (400, "validation_error")
        assert ImportLog.objects.count() == 0

    def test_api_accepts_name_at_the_limit(self) -> None:
        """B20261221084755-03, A03-04, API-C06: 248자 파일명은 받는다."""
        assert self.upload_named(NAME_LIMIT).status_code == 201
