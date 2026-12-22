"""앱 정보·고지·백업 API 테스트 (T-21, API-C01~C05, AC-15.7, AC-17.4). 값은 모두 지어낸 것이다."""

import json
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

from django.test import Client, TestCase, TransactionTestCase, override_settings

from apps.core.models import AppInfo, Backup, ImportLog
from apps.core.startup import record_app_info

INFO = "/api/v1/core/info"
NOTICES = "/api/v1/core/notices"
BACKUPS = "/api/v1/core/backups"


def _mark(name: str) -> None:
    """되돌리기 전후를 구별할 업무 데이터 대신 쓰는 행."""
    ImportLog.objects.create(file_name=name, form_name="f", form_version=1, source_pc="PC")


def _marks() -> set[str]:
    return set(ImportLog.objects.values_list("file_name", flat=True))


class InfoTests(TestCase):
    # G2-01 A06-04: 앱 정보는 GET 이 아니라 시작 때(record_app_info) 기록한다.
    # 시작을 흉내 낸 뒤 읽는다.
    def test_info_reports_build_settings(self) -> None:
        with override_settings(APP_VERSION="1.2.3", COMMIT_SHA="c" * 40, FORM_VERSION=2):
            record_app_info()
            body = self.client.get(INFO).json()
        self.assertEqual(
            (body["app_version"], body["commit_sha"], body["form_version"]), ("1.2.3", "c" * 40, 2)
        )
        self.assertGreater(body["schema_version"], 0)

    def test_info_keeps_one_row_and_first_installed_at_after_upgrade(self) -> None:
        record_app_info()
        first = self.client.get(INFO).json()
        with override_settings(APP_VERSION="9.9.9"):
            record_app_info()
            second = self.client.get(INFO).json()
        self.assertEqual(second["app_version"], "9.9.9")
        self.assertEqual(second["installed_at"], first["installed_at"])
        self.assertEqual(AppInfo.objects.count(), 1)


class NoticeTests(TestCase):
    def test_notices_come_from_the_bundle_file(self) -> None:
        rows = [{"name": "django", "version": "6.1", "license": "BSD-3-Clause", "text": "전문"}]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "notices.json"
            with override_settings(NOTICES_FILE=path):
                self.assertEqual(self.client.get(NOTICES).json(), [])
                path.write_text(json.dumps(rows), encoding="utf-8")
                self.assertEqual(self.client.get(NOTICES).json(), rows)


class BackupTests(TransactionTestCase):
    """되돌리기는 DB 전체를 바꾸므로 시험을 트랜잭션으로 감싸지 않는다."""

    def setUp(self) -> None:
        self.data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(DATA_DIR=self.data_dir))

    def backup(self) -> dict[str, Any]:
        response = self.client.post(BACKUPS)
        self.assertEqual(response.status_code, 201)
        return response.json()

    def ids(self) -> list[str]:
        return [row["id"] for row in self.client.get(BACKUPS).json()]

    def restore(self, backup_id: str) -> Any:
        return self.client.post(f"{BACKUPS}/{backup_id}/restore")

    def test_manual_backup_is_listed_first(self) -> None:
        first, second = self.backup(), self.backup()
        self.assertEqual((second["reason"], self.ids()), ("manual", [second["id"], first["id"]]))
        self.assertTrue((self.data_dir / "backups" / second["file_name"]).is_file())

    def test_restore_brings_data_back_and_keeps_the_way_forward(self) -> None:
        _mark("old")
        target = self.backup()
        _mark("new")
        response = self.restore(target["id"])
        self.assertEqual((response.status_code, response.json()["reason"]), (200, "restore"))
        self.assertEqual(_marks(), {"old"})
        rows = self.client.get(BACKUPS).json()
        self.assertEqual(rows, [response.json(), target])
        # 되돌리기 전 백업으로 다시 돌아올 수 있다.
        self.assertEqual(self.restore(response.json()["id"]).status_code, 200)
        self.assertEqual(_marks(), {"old", "new"})

    def test_oldest_of_ten_can_be_restored(self) -> None:
        _mark("old")
        oldest = self.backup()
        _mark("new")
        for _ in range(9):
            self.backup()
        self.assertEqual(self.restore(oldest["id"]).status_code, 200)
        self.assertEqual(_marks(), {"old"})
        self.assertEqual(len(self.ids()), 10)
        files = {path.name for path in (self.data_dir / "backups").iterdir()}
        self.assertEqual(files, set(Backup.objects.values_list("file_name", flat=True)))

    def test_failure_midway_leaves_current_data(self) -> None:
        _mark("old")
        target = self.backup()
        _mark("new")
        with mock.patch("apps.core.services.call_command", side_effect=RuntimeError("x")):
            response = self.restore(target["id"])
        self.assertEqual((response.status_code, response.json()["code"]), (500, "server_error"))
        self.assertEqual(_marks(), {"old", "new"})
        self.assertIn(target["id"], self.ids())

    def test_unwritable_backup_is_reported(self) -> None:
        """디스크 부족·권한 오류는 JSON 오류로 알리고 목록에 남기지 않는다."""
        target = self.backup()
        with mock.patch.object(Path, "write_bytes", side_effect=OSError(28, "full")):
            responses = [self.client.post(BACKUPS), self.restore(target["id"])]
        for response in responses:
            self.assertEqual((response.status_code, response.json()["code"]), (500, "server_error"))
            self.assertIn("백업", response.json()["message"])
        self.assertEqual(self.ids(), [target["id"]])

    def test_full_disk_while_copying_is_reported(self) -> None:
        target = self.backup()
        with mock.patch("apps.core.services.shutil.copy2", side_effect=OSError(28, "full")):
            response = self.restore(target["id"])
        self.assertEqual((response.status_code, response.json()["code"]), (500, "server_error"))
        self.assertEqual(self.ids(), [target["id"]])

    def test_locked_old_backup_does_not_stop_a_new_one(self) -> None:
        """윈도에서 오래된 파일이 열려 있어 지우지 못하면 목록에 남겨 두고 다음에 지운다."""
        for _ in range(10):
            self.backup()
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("locked")):
            self.backup()
        self.assertEqual(len(self.ids()), 11)
        self.backup()
        self.assertEqual(len(self.ids()), 10)

    def test_failed_recovery_does_not_claim_data_is_safe(self) -> None:
        """지금 데이터로 돌아오는 것까지 실패하면 그대로라고 말하지 않고 백업 이름을 알린다."""
        target = self.backup()
        with mock.patch("apps.core.services._load_database", side_effect=OSError("x")):
            response = self.restore(target["id"])
        message = response.json()["message"]
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("그대로", message)
        self.assertIn(Backup.objects.get(reason="restore").file_name, message)

    def test_damaged_file_is_refused_without_new_backup(self) -> None:
        target = self.backup()
        (self.data_dir / "backups" / target["file_name"]).write_bytes(b"broken")
        self.assertEqual(self.restore(target["id"]).status_code, 500)
        self.assertEqual(self.ids(), [target["id"]])

    def test_unknown_backup_is_404(self) -> None:
        response = self.restore("00000000-0000-4000-8000-000000000001")
        self.assertEqual((response.status_code, response.json()["code"]), (404, "not_found"))

    def test_changes_need_csrf_token(self) -> None:
        target = self.backup()
        client = Client(enforce_csrf_checks=True)
        for url in (BACKUPS, f"{BACKUPS}/{target['id']}/restore"):
            self.assertEqual(client.post(url).status_code, 403)
        client.get(BACKUPS)
        token = client.cookies["csrftoken"].value
        self.assertEqual(client.post(BACKUPS, headers={"X-CSRFToken": token}).status_code, 201)
