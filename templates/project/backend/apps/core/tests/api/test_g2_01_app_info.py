"""앱 정보는 시작할 때 한 번 기록하고 GET 은 읽기만 한다 (G2-01, A06-04, API-C01, AC-17.4).

GET 이 하던 쓰기는 쓰기 잠금 밖이라 되돌리기와 겹칠 수 있었다. 값은 모두 지어낸 것이다.
"""

import importlib
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.db import DatabaseError
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings

from apps.core.models import AppInfo
from apps.core.startup import record_app_info

INFO = "/api/v1/core/info"
BACKUPS = "/api/v1/core/backups"


class RecordTests(TestCase):
    def test_record_writes_build_settings_and_schema_version(self) -> None:
        """G2-01, A06-04, API-C01: 시작 때 설정의 버전·커밋·묶음 해시·양식 버전을 기록한다."""
        with override_settings(
            APP_VERSION="1.2.3", COMMIT_SHA="c" * 40, BUNDLE_SHA256="b" * 64, FORM_VERSION=2
        ):
            record_app_info()
        info = AppInfo.objects.get()
        self.assertEqual(
            (info.app_version, info.commit_sha, info.bundle_sha256, info.form_version),
            ("1.2.3", "c" * 40, "b" * 64, 2),
        )
        self.assertGreater(info.schema_version, 0)

    def test_record_after_upgrade_keeps_one_row_and_first_installed_at(self) -> None:
        """G2-01, A06-04, AC-17.4: 새 버전으로 시작해도 행은 하나이고 설치 시각은 처음 값이다."""
        first = record_app_info()
        with override_settings(APP_VERSION="9.9.9"):
            second = record_app_info()
        self.assertEqual((second.app_version, second.installed_at), ("9.9.9", first.installed_at))
        self.assertEqual(AppInfo.objects.count(), 1)


class InfoReadOnlyTests(TestCase):
    def test_get_does_not_write_app_info(self) -> None:
        """G2-01, A06-04: 기록이 없으면 GET 은 행을 만들지 않고 공통 오류 형식으로 답한다."""
        response = self.client.get(INFO)
        self.assertEqual((response.status_code, response.json()["code"]), (500, "server_error"))
        self.assertTrue(response.json()["message"])
        self.assertFalse(AppInfo.objects.exists())

    def test_get_reports_what_was_recorded_at_start(self) -> None:
        """G2-01, A06-04, API-C01: 시작 뒤 설정이 달라져도 GET 은 기록을 읽기만 한다."""
        with override_settings(APP_VERSION="1.0.0"):
            record_app_info()
        with override_settings(APP_VERSION="2.0.0"):
            body = self.client.get(INFO).json()
        self.assertEqual(body["app_version"], "1.0.0")
        self.assertEqual(AppInfo.objects.get().app_version, "1.0.0")


class RestoreKeepsRunningInfoTests(TransactionTestCase):
    """되돌리기는 DB 를 통째로 바꾼다. 앱 정보는 지금 실행 중인 앱의 것으로 남아야 한다."""

    def test_restore_keeps_app_info_of_the_running_app(self) -> None:
        """G2-01, A06-04, API-C05, AC-17.4: 옛 버전 때 백업으로 되돌려도 앱 정보는 지금 버전이다."""
        data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(DATA_DIR=data_dir))
        with override_settings(APP_VERSION="1.0.0"):
            record_app_info()
            old = self.client.post(BACKUPS).json()
        with override_settings(APP_VERSION="2.0.0"):
            running = record_app_info()
            response = self.client.post(f"{BACKUPS}/{old['id']}/restore")
        self.assertEqual(response.status_code, 200)
        info = AppInfo.objects.get()
        self.assertEqual((info.app_version, info.installed_at), ("2.0.0", running.installed_at))


class StartPointTests(SimpleTestCase):
    """기록을 부르는 곳: 개발 서버 진입점 (G2-01, A06-04).

    배포 앱의 런처(packaging/launcher.py)는 마이그레이션 직후 같은 함수를 부른다(T-27 범위).
    """

    def test_dev_server_entry_records_once_on_import(self) -> None:
        """G2-01, A06-04: 개발 서버(runserver)는 기록하는 진입점을 쓰고 불러올 때 한 번 기록한다."""
        self.assertEqual(settings.WSGI_APPLICATION, "config.dev_wsgi.application")
        sys.modules.pop("config.dev_wsgi", None)
        with mock.patch("apps.core.startup.record_app_info") as record:
            module = importlib.import_module("config.dev_wsgi")
        record.assert_called_once_with()
        self.assertTrue(callable(module.application))

    def test_dev_server_starts_even_before_migrate(self) -> None:
        """G2-01, A06-04: 아직 migrate 하지 않은 DB 라도 개발 서버는 뜬다(기록은 건너뛴다)."""
        sys.modules.pop("config.dev_wsgi", None)
        with mock.patch("apps.core.startup.record_app_info", side_effect=DatabaseError("x")):
            module = importlib.import_module("config.dev_wsgi")
        self.assertTrue(callable(module.application))
