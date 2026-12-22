"""되돌리기 안전 테스트 (B20261221084755-01, A05-02, A05-03, A03-03, FR-08, US-08).

값은 모두 지어낸 것이다. 쓰기 잠금 미들웨어는 DB 없이 가짜 응답 함수로 시험한다.
"""

import hashlib
import json
import sqlite3
import tempfile
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase, override_settings

from apps.core.domain import RestoreFailed
from apps.core.models import Backup, ImportLog
from apps.core.services import create_backup, restore_backup

NOW = datetime(2026, 12, 21, 9, 0, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 21, 9, 5, 0, tzinfo=UTC)
WAIT = 1.0


def _middleware(get_response: Callable[[HttpRequest], HttpResponse]) -> Callable[..., HttpResponse]:
    """계획된 경로(apps.core.middleware)의 미들웨어를 만든다."""
    from apps.core.middleware import WriteLockMiddleware

    return WriteLockMiddleware(get_response)


class WriteLockMiddlewareTests(SimpleTestCase):
    """쓰기 요청은 한 번에 하나만 처리한다 (A05-02)."""

    def setUp(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.order: list[str] = []
        self.responses: dict[str, int] = {}
        self.middleware = _middleware(self._view)
        self.factory = RequestFactory()

    def _view(self, request: HttpRequest) -> HttpResponse:
        tag = request.path.strip("/")
        self.order.append(f"start-{tag}")
        if tag == "first":
            self.entered.set()
            self.release.wait(WAIT * 5)
        self.order.append(f"end-{tag}")
        return HttpResponse("ok")

    def _run(self, method: str, path: str) -> threading.Thread:
        def call() -> None:
            request = getattr(self.factory, method)(path)
            self.responses[f"{method}{path}"] = self.middleware(request).status_code

        thread = threading.Thread(target=call)
        thread.start()
        return thread

    def test_post_waits_for_running_post_and_completes_after_it(self) -> None:
        """B20261221084755-01, A05-02, FR-08: 쓰기 요청 중 다른 쓰기 요청은 끝날 때까지 기다린다."""
        first = self._run("post", "/first")
        self.assertTrue(self.entered.wait(WAIT))
        second = self._run("post", "/second")
        second.join(0.3)
        self.assertTrue(second.is_alive())
        self.assertNotIn("start-second", self.order)
        self.release.set()
        first.join(WAIT * 5)
        second.join(WAIT * 5)
        self.assertEqual(self.order, ["start-first", "end-first", "start-second", "end-second"])
        self.assertEqual(self.responses, {"post/first": 200, "post/second": 200})

    def test_get_is_not_blocked_by_running_post(self) -> None:
        """B20261221084755-01, A05-02: 읽기 요청은 쓰기 요청이 진행 중이어도 막히지 않는다."""
        first = self._run("post", "/first")
        self.assertTrue(self.entered.wait(WAIT))
        reader = self._run("get", "/read")
        reader.join(WAIT)
        self.assertFalse(reader.is_alive())
        self.assertEqual(self.responses.get("get/read"), 200)
        self.release.set()
        first.join(WAIT * 5)

    def test_post_gets_503_server_error_when_lock_wait_times_out(self) -> None:
        """B20261221084755-01, A05-02, FR-08: 기다리다 제한 시간이 지나면 503 server_error 이다."""
        with override_settings(WRITE_LOCK_TIMEOUT=0.1):
            first = self._run("post", "/first")
            self.assertTrue(self.entered.wait(WAIT))
            # G2-01 S4: JSON 503 은 /api/ 요청의 응답이다. 화면 요청은 HTML 503 이 된다.
            request = self.factory.post("/api/v1/second")
            response = self.middleware(request)
            self.release.set()
            first.join(WAIT * 5)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Content-Type"].split(";")[0], "application/json")
        body = json.loads(response.content)
        self.assertEqual(body["code"], "server_error")
        self.assertTrue(body["message"])
        self.assertNotIn("start-second", self.order)

    def test_lock_is_released_when_the_view_raises(self) -> None:
        """B20261221084755-01, A05-02: 처리 중 예외가 나도 잠금은 풀려 다음 쓰기가 진행된다."""

        def boom(request: HttpRequest) -> HttpResponse:
            raise RuntimeError("x")

        with self.assertRaises(RuntimeError):
            _middleware(boom)(self.factory.post("/boom"))
        done = self._run("post", "/second")
        done.join(WAIT)
        self.assertFalse(done.is_alive())
        self.assertEqual(self.responses["post/second"], 200)


class SettingsTests(SimpleTestCase):
    def test_settings_install_write_lock_middleware(self) -> None:
        """B20261221084755-01, A05-02, FR-08: 쓰기 잠금 미들웨어가 MIDDLEWARE 에 들어 있다."""
        self.assertIn("apps.core.middleware.WriteLockMiddleware", settings.MIDDLEWARE)

    def test_sqlite_busy_timeout_is_at_least_30_seconds(self) -> None:
        """B20261221084755-01, A03-03: 긴 쓰기를 기다리는 쓰기가 곧바로 잠김 오류가 나지 않는다."""
        options = settings.DATABASES["default"]["OPTIONS"]
        self.assertGreaterEqual(options.get("timeout", 0), 30)


class NewerBackupTests(TransactionTestCase):
    """새 앱 버전이 만든 백업은 되돌리지 않는다 (A05-03, US-08)."""

    def setUp(self) -> None:
        self.data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(DATA_DIR=self.data_dir))

    def _future_backup(self) -> Backup:
        item = create_backup(Backup.Reason.MANUAL, self.data_dir, "9.9.9", NOW)
        path = self.data_dir / "backups" / item.file_name
        conn = sqlite3.connect(path)
        conn.execute(
            "insert into django_migrations(app, name, applied) "
            "values ('core', '9999_future', '2026-12-21 00:00:00')"
        )
        conn.commit()
        conn.close()
        item.sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        item.save()
        return item

    def _mark(self, name: str) -> None:
        ImportLog.objects.create(file_name=name, form_name="f", form_version=1, source_pc="PC")

    def test_restore_rejects_backup_with_unknown_migration(self) -> None:
        """B20261221084755-01, A05-03, US-08: 모르는 마이그레이션이 든 백업은 RestoreFailed 이다."""
        item = self._future_backup()
        self._mark("now")
        with self.assertRaises(RestoreFailed) as caught:
            restore_backup(item, self.data_dir, "0.1.0", LATER)
        self.assertIn("새 버전", str(caught.exception))

    def test_rejected_restore_leaves_data_and_no_extra_backup(self) -> None:
        """B20261221084755-01, A05-03, US-08: 거부하면 DB 는 그대로이고 직전 백업이 남지 않는다."""
        item = self._future_backup()
        self._mark("now")
        with self.assertRaises(RestoreFailed):
            restore_backup(item, self.data_dir, "0.1.0", LATER)
        self.assertEqual(set(ImportLog.objects.values_list("file_name", flat=True)), {"now"})
        self.assertEqual(list(Backup.objects.values_list("pk", flat=True)), [item.pk])
        files = {p.name for p in (self.data_dir / "backups").iterdir()}
        self.assertEqual(files, {item.file_name})

    def test_api_reports_rejected_restore_as_existing_error_response(self) -> None:
        """B20261221084755-01, A05-03, US-08: API-C05 는 기존 오류(500 server_error)로 답한다."""
        item = self._future_backup()
        response = self.client.post(f"/api/v1/core/backups/{item.pk}/restore")
        self.assertEqual((response.status_code, response.json()["code"]), (500, "server_error"))
        self.assertIn("새 버전", response.json()["message"])
        self.assertEqual(Backup.objects.count(), 1)
