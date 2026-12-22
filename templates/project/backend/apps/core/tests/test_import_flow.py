"""가짜 업무 양식으로 엑셀 가져오기 미리보기·반영 경로를 시험한다 (T-17, T-21, G2-01, G2-05).

관련: AC-16.1~16.8, API-C06, API-C07, BR-25, BR-27, K-07. 값은 모두 지어낸 것이다.
업무 앱이 없어도 core 의 가져오기 흐름을 덮도록 시험 전용 모델을 쓴다. 이 모델은 전역 앱
목록이 아닌 따로 만든 Apps 에 등록해 makemigrations·스키마 비교에 보이지 않고, 표는 시험
클래스가 시작할 때 만들고 끝날 때 지운다.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from django.apps.registry import Apps
from django.db import connection, models
from django.test import TestCase

from apps.core.domain import (
    MAX_ROW_VERSION,
    ROW_ERROR_KEY,
    BusinessRuleViolation,
    Column,
    ConflictChanged,
    ConflictChoices,
    ExcelForm,
    PcIdentity,
    SheetData,
    SheetRow,
)
from apps.core.excel.workbook import read_import, write_export
from apps.core.models import Backup, BaseRecord, ImportIssue, ImportLog
from apps.core.services import apply_import, preview_import

FAKE_APPS = Apps()
HERE = PcIdentity("00000000-0000-4000-8000-0000000000a1", "이 PC")
OTHER = PcIdentity("00000000-0000-4000-8000-0000000000b2", "다른 PC")
THIRD = PcIdentity("00000000-0000-4000-8000-0000000000c3", "셋째 PC")
NOW = datetime(2027, 1, 15, 9, 0, tzinfo=UTC)
NEW_ID = uuid.UUID("00000000-0000-4000-8000-000000000999")


class FakeItem(BaseRecord):
    """시험 전용 업무 행: 코드와 이름. 전역 앱 목록에 올리지 않는다."""

    code = models.CharField(max_length=20)
    name = models.CharField(max_length=50)

    class Meta:
        apps = FAKE_APPS
        app_label = "core_fake"
        db_table = "test_core_fake_item"


def write_item(instance: BaseRecord, values: dict[str, Any]) -> None:
    """화면과 같은 쓰기 함수 흉내: 가짜 규칙 BR-98(코드 중복), BR-99(이름 필수)를 본다."""
    for name, value in values.items():
        setattr(instance, name, value)
    if not getattr(instance, "name", ""):
        raise BusinessRuleViolation("BR-99", "이름을 적으세요.")
    same = FakeItem.objects.filter(code=getattr(instance, "code", "")).exclude(id=instance.id)
    if same.exists():
        raise BusinessRuleViolation("BR-98", "같은 코드가 이미 있습니다.")
    instance.save()


FORM = ExcelForm(
    name="items",
    title="품목",
    version=1,
    model=FakeItem,
    columns=(Column("코드", "code"), Column("이름", "name")),
    write=write_item,
)


def _backup(reason: str) -> Backup:
    return Backup.objects.create(
        file_name=f"db_{uuid.uuid4().hex}.sqlite3",
        reason=reason,
        app_version="0.1.0",
        size_bytes=0,
        sha256="",
    )


class _FlowCase(TestCase):
    """시험 전용 표를 클래스 트랜잭션 밖에서 만들고 지운다(SQLite 스키마 변경 제약)."""

    @classmethod
    def setUpClass(cls) -> None:
        with connection.schema_editor() as editor:
            editor.create_model(FakeItem)
        super().setUpClass()

    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        with connection.schema_editor() as editor:
            editor.delete_model(FakeItem)

    def setUp(self) -> None:
        self.a = FakeItem.objects.create(code="A1", name="가")
        self.b = FakeItem.objects.create(code="B1", name="나")
        self.c = FakeItem.objects.create(code="C1", name="다")
        FakeItem.objects.filter(id=self.c.id).update(row_version=2)
        self.c.refresh_from_db()

    def row(
        self, number: int, item: FakeItem | None, version: int | None, **values: Any
    ) -> SheetRow:
        base = {"code": item.code, "name": item.name} if item else {}
        stamp = item.updated_at if item else None
        record_id = item.id if item else values.pop("record_id", None)
        return SheetRow(number, record_id, version, {**base, **values}, stamp)

    def sheet(self, *rows: SheetRow, pc: PcIdentity = HERE) -> SheetData:
        return SheetData(FORM.name, FORM.version, pc.id, rows, pc.name)

    def issues(self, log: ImportLog) -> list[tuple[int, str, str]]:
        found = ImportIssue.objects.filter(import_log=log).order_by("row_number")
        return list(found.values_list("row_number", "kind", "br_id"))

    def values(self) -> dict[str, tuple[str, int]]:
        return {i.code: (i.name, i.row_version) for i in FakeItem.objects.all()}


class PreviewTests(_FlowCase):
    """미리보기는 행을 나누고 사유를 남기며 DB 는 바꾸지 않는다 (T-17, AC-16.2~16.4, API-C06)."""

    def mixed(self) -> SheetData:
        return self.sheet(
            self.row(2, self.a, 1),  # 변화 없음
            self.row(3, self.b, 1, name="나수정"),  # 바뀐 행(이 DB 가 내보낸 상태)
            self.row(4, None, None, record_id=NEW_ID, code="N1", name="새"),  # 새 행
            self.row(5, self.a, 1, **{ROW_ERROR_KEY: "날짜를 읽을 수 없습니다."}),  # 읽기 오류
            self.row(6, self.a, MAX_ROW_VERSION, name="큼"),  # 버전이 너무 큼
            self.row(7, self.a, None, name="버전 없음"),  # 있는 행인데 버전이 빔
            self.row(8, self.c, 1, name="옛 파일"),  # 파일 버전이 DB 보다 낮음
            self.row(9, self.b, 5, name="새 파일"),  # 파일 버전이 DB 보다 높음
            self.row(10, None, None, code="N2", name=""),  # 쓰기 함수의 BR 위반
        )

    def test_rows_are_counted_by_kind(self) -> None:
        """T-17, AC-16.2~16.4: 새 행·바뀐 행·거부·충돌 수와 변화 없음(나머지)."""
        log = preview_import(FORM, self.mixed(), "품목.xlsx")
        counts = (log.rows_total, log.rows_added, log.rows_updated)
        self.assertEqual(counts, (9, 1, 1))
        self.assertEqual((log.rows_rejected, log.rows_conflict), (4, 2))
        self.assertEqual(log.status, ImportLog.Status.PREVIEW)
        self.assertEqual(log.source_pc, HERE.id)

    def test_rejected_and_conflict_rows_leave_reasons(self) -> None:
        """T-17, AC-16.2, AC-16.4: 거부·충돌 행은 행 번호와 BR 을 남긴다."""
        log = preview_import(FORM, self.mixed(), "품목.xlsx")
        expected = [
            (5, "rejected", ""),
            (6, "rejected", ""),
            (7, "rejected", ""),
            (8, "conflict", ""),
            (9, "conflict", ""),
            (10, "rejected", "BR-99"),
        ]
        self.assertEqual(self.issues(log), expected)

    def test_preview_does_not_change_data(self) -> None:
        """T-17, AC-16.3: 미리보기는 써 본 뒤 되돌린다."""
        before = self.values()
        preview_import(FORM, self.mixed(), "품목.xlsx")
        self.assertEqual(self.values(), before)


class ApplyTests(_FlowCase):
    """반영은 백업 뒤 한 번에 쓰고 충돌은 고른 쪽을 따른다 (T-17, AC-16.4~16.8, BR-25, BR-27)."""

    def conflicts(self) -> SheetData:
        return self.sheet(
            self.row(2, self.b, 1, name="나수정"),
            self.row(3, None, None, record_id=NEW_ID, code="N1", name="새"),
            self.row(4, self.c, 3, name="다파일"),  # 충돌: file 을 고른다
            self.row(5, self.a, 2, name="가파일"),  # 충돌: 고르지 않으면 mine
        )

    def test_apply_writes_added_updated_and_file_choice(self) -> None:
        """T-17, AC-16.4, AC-16.8: file 고른 충돌만 덮고 mine 은 그대로, 출처는 파일명."""
        sheet = self.conflicts()
        log = preview_import(FORM, sheet, "품목.xlsx")
        applied = apply_import(log, FORM, sheet, ConflictChoices({4: "file"}), _backup)
        self.assertEqual(applied.status, ImportLog.Status.APPLIED)
        self.assertTrue(Backup.objects.filter(file_name=applied.backup_name).exists())
        expected = {"A1": ("가", 1), "B1": ("나수정", 2), "C1": ("다파일", 4), "N1": ("새", 1)}
        self.assertEqual(self.values(), expected)
        self.assertEqual(FakeItem.objects.get(id=NEW_ID).updated_source, "import:품목.xlsx")
        picks = ImportIssue.objects.filter(import_log=log).order_by("row_number")
        self.assertEqual(list(picks.values_list("resolution", flat=True)), ["file", "mine"])

    def test_apply_twice_violates_br27(self) -> None:
        """T-17, BR-27: 이미 반영한 기록은 다시 반영하지 않는다."""
        sheet = self.conflicts()
        log = apply_import(
            preview_import(FORM, sheet, "품목.xlsx"), FORM, sheet, ConflictChoices(), _backup
        )
        with self.assertRaises(BusinessRuleViolation) as caught:
            apply_import(log, FORM, sheet, ConflictChoices(), _backup)
        self.assertEqual(caught.exception.br_id, "BR-27")

    def test_row_changed_after_the_conflict_screen_is_not_overwritten(self) -> None:
        """T-17, AC-16.4: 화면에서 본 버전과 지금 버전이 다르면 ConflictChanged 이고 쓰지 않는다."""
        sheet = self.conflicts()
        log = preview_import(FORM, sheet, "품목.xlsx")
        choices = ConflictChoices({4: "file"}, {4: 1})
        with self.assertRaises(ConflictChanged):
            apply_import(log, FORM, sheet, choices, _backup)
        self.assertEqual(self.values()["C1"], ("다", 2))

    def test_rule_broken_only_at_apply_time_is_recorded(self) -> None:
        """B20261221084755-03 A04-01: 미리보기 뒤 생긴 위반은 반영 때 거부로 기록하고 센다."""
        sheet = self.sheet(self.row(2, None, None, record_id=NEW_ID, code="Z9", name="새"))
        log = preview_import(FORM, sheet, "품목.xlsx")
        self.assertEqual((log.rows_added, self.issues(log)), (1, []))
        FakeItem.objects.create(code="Z9", name="먼저")
        applied = apply_import(log, FORM, sheet, ConflictChoices(), _backup)
        self.assertEqual(self.issues(log), [(2, "rejected", "BR-98")])
        self.assertEqual((applied.rows_added, applied.rows_rejected), (0, 1))
        self.assertFalse(FakeItem.objects.filter(id=NEW_ID).exists())

    def test_row_rejected_in_preview_is_not_recorded_twice(self) -> None:
        """B20261221084755-03 A04-01: 미리보기에서 거부한 행은 반영 때 다시 적지 않는다."""
        sheet = self.sheet(self.row(2, None, None, code="N2", name=""))
        log = preview_import(FORM, sheet, "품목.xlsx")
        applied = apply_import(log, FORM, sheet, ConflictChoices(), _backup)
        self.assertEqual(self.issues(log), [(2, "rejected", "BR-99")])
        self.assertEqual(applied.rows_rejected, 1)


class SourcePcTests(_FlowCase):
    """같은 PC 에서 받은 행만 묻지 않고 갱신한다. PC 는 설치 ID 로 가린다 (T-21, G2-01 K-07)."""

    def receive(self, pc: PcIdentity, name: str, file_name: str, version: int) -> None:
        sheet = self.sheet(self.row(2, self.a, version, name=name), pc=pc)
        log = preview_import(FORM, sheet, file_name)
        apply_import(log, FORM, sheet, ConflictChoices({2: "file"}), _backup)
        self.a.refresh_from_db()

    def next_file(self, pc: PcIdentity) -> ImportLog:
        """updated_at 이 빈 버전 2 파일: 받은 PC 와 같은 PC 인지로만 판정된다."""
        row = SheetRow(2, self.a.id, 2, {"code": "A1", "name": "다음"}, None)
        return preview_import(FORM, self.sheet(row, pc=pc), "다음.xlsx")

    def test_next_file_from_the_same_install_is_update(self) -> None:
        """T-21, K-07: 받은 PC 의 다음 파일은 충돌 없이 바뀐 행이다."""
        self.receive(OTHER, "가B", "b.xlsx", 1)
        self.assertEqual((self.a.name, self.a.updated_source), ("가B", "import:b.xlsx"))
        log = self.next_file(OTHER)
        self.assertEqual((log.rows_updated, log.rows_conflict), (1, 0))

    def test_file_from_another_install_is_conflict(self) -> None:
        """T-21, K-07: 다른 설치의 파일은 같은 버전이라도 충돌로 묻는다."""
        self.receive(OTHER, "가B", "b.xlsx", 1)
        self.assertEqual(self.next_file(THIRD).rows_conflict, 1)

    def test_file_with_unknown_install_is_conflict(self) -> None:
        """G2-01 K-07: 설치 ID 를 모르는 옛 파일은 받은 행으로 치지 않는다."""
        self.receive(OTHER, "가B", "b.xlsx", 1)
        self.assertEqual(self.next_file(PcIdentity("", "옛 PC")).rows_conflict, 1)

    def test_same_file_name_from_two_installs_is_conflict(self) -> None:
        """T-21: 같은 이름의 파일을 두 PC 에서 받았으면 누구 것인지 몰라 충돌이다."""
        self.receive(OTHER, "가B", "같은.xlsx", 1)
        self.receive(THIRD, "가C", "같은.xlsx", 3)
        row = SheetRow(2, self.a.id, self.a.row_version, {"code": "A1", "name": "다음"}, None)
        log = preview_import(FORM, self.sheet(row, pc=OTHER), "다음.xlsx")
        self.assertEqual(log.rows_conflict, 1)


class WorkbookRoundTripTests(_FlowCase):
    """내보낸 파일을 그대로 가져오면 바뀐 행이 없다 (T-17, AC-16.1, API-C09)."""

    def test_untouched_export_is_all_unchanged(self) -> None:
        """T-17, AC-16.1: 실제 모델 행을 내보내고 읽어 미리보기하면 변화 없음뿐이다."""
        rows = FakeItem.objects.order_by("code")
        sheet = read_import(write_export(FORM, rows, HERE, NOW + timedelta(days=1)), FORM)
        log = preview_import(FORM, sheet, "품목.xlsx")
        self.assertEqual(log.rows_total, 3)
        changed = (log.rows_added, log.rows_updated, log.rows_rejected, log.rows_conflict)
        self.assertEqual(changed, (0, 0, 0, 0))
        self.assertEqual(sheet.source_pc, HERE.id)
