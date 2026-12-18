"""공통 테이블 모델 테스트 (T-16, ERD §6). 값은 모두 지어낸 고정값이다."""

import uuid
from datetime import UTC, datetime

from django.test import TestCase

from apps.core.models import AppInfo, Backup, ImportIssue, ImportLog


class CommonTableTests(TestCase):
    def _import_log(self) -> ImportLog:
        return ImportLog.objects.create(
            file_name="수강기록_v1_20260101.xlsx",
            form_name="수강기록",
            form_version=1,
            source_pc="PC-TEST-01",
        )

    def test_import_log_defaults(self) -> None:
        log = self._import_log()
        log.refresh_from_db()
        self.assertIsInstance(log.id, uuid.UUID)
        self.assertEqual(log.status, ImportLog.Status.PREVIEW)
        self.assertEqual(log.rows_total, 0)
        self.assertEqual(log.rows_conflict, 0)
        self.assertEqual(log.backup_name, "")
        self.assertIsNotNone(log.created_at)

    def test_import_issue_belongs_to_log(self) -> None:
        log = self._import_log()
        issue = ImportIssue.objects.create(
            import_log=log,
            row_number=3,
            kind=ImportIssue.Kind.REJECTED,
            br_id="BR-02",
            message="종료일이 시작일보다 앞선다",
        )
        self.assertEqual(list(log.issues.all()), [issue])
        self.assertIsNone(issue.record_id)
        self.assertEqual(issue.resolution, "")

    def test_app_info_and_backup_are_saved(self) -> None:
        AppInfo.objects.create(
            app_version="0.1.0",
            commit_sha="a" * 40,
            schema_version=1,
            form_version=1,
            installed_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        backup = Backup.objects.create(
            file_name="db_0.1.0_20260101T000000.sqlite3",
            reason=Backup.Reason.MIGRATION,
            app_version="0.1.0",
            size_bytes=4096,
            sha256="b" * 64,
        )
        self.assertEqual(AppInfo.objects.get().bundle_sha256, "")
        self.assertEqual(Backup.objects.get().reason, "migration")
        self.assertIsNotNone(backup.created_at)

    def test_table_names_follow_erd(self) -> None:
        tables = [m._meta.db_table for m in (AppInfo, ImportLog, ImportIssue, Backup)]
        self.assertEqual(
            tables, ["core_app_info", "core_import_log", "core_import_issue", "core_backup"]
        )
