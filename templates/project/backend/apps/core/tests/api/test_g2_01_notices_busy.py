"""깨진 고지 파일과 쓰기 잠금 시간 초과의 응답 (G2-01, A11-01, A11-03, S4, API-C02).

값은 모두 지어낸 것이다. 쓰기 잠금은 DB 없이 가짜 응답 함수로 시험한다.
"""

import json
import tempfile
import threading
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.core.domain import NoticesUnreadable
from apps.core.middleware import WriteLockMiddleware
from apps.core.selectors import read_notices

NOTICES = "/api/v1/core/notices"
BROKEN = {
    "JSON 아님": "{깨짐",
    "빈 파일": "",
    "목록 아님": '{"name": "x"}',
    "항목이 객체 아님": '["x"]',
    "라이선스 빠짐": '[{"name": "x", "version": "1"}]',
    "전문이 글자 아님": '[{"name": "x", "version": "1", "license": "MIT", "text": 3}]',
}


class NoticesTests(SimpleTestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "notices.json"
        self.enterContext(override_settings(NOTICES_FILE=self.path))

    def test_missing_file_is_an_empty_list(self) -> None:
        """G2-01, A11-01, API-C02: 파일이 없으면(개발 중) 빈 목록이다. 깨진 것과 구분한다."""
        self.assertEqual(read_notices(self.path), [])
        response = self.client.get(NOTICES)
        self.assertEqual((response.status_code, response.json()), (200, []))

    def test_broken_file_is_not_swallowed(self) -> None:
        """G2-01, A11-01: 깨졌거나 모양이 틀린 파일은 빈 목록이 아니라 NoticesUnreadable 이다."""
        for case, body in BROKEN.items():
            with self.subTest(case=case):
                self.path.write_text(body, encoding="utf-8")
                with self.assertRaises(NoticesUnreadable):
                    read_notices(self.path)

    def test_api_answers_broken_file_in_common_error_format(self) -> None:
        """G2-01, A11-03, API-C02, 7-cli-spec §7: 깨진 파일은 server_error 와 사유로 답한다."""
        for case, body in BROKEN.items():
            with self.subTest(case=case):
                self.path.write_text(body, encoding="utf-8")
                response = self.client.get(NOTICES)
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.json()["code"], "server_error")
                self.assertIn("고지", response.json()["message"])

    def test_text_is_optional(self) -> None:
        """G2-01, API-C02: 전문(text)은 없어도 된다."""
        rows = [{"name": "x", "version": "1", "license": "MIT"}]
        self.path.write_text(json.dumps(rows), encoding="utf-8")
        self.assertEqual(read_notices(self.path), rows)


class BusyResponseTests(SimpleTestCase):
    """쓰기 잠금을 기다리다 시간이 지났을 때 (G2-01, S4, A05-02)."""

    def setUp(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.middleware = WriteLockMiddleware(self._view)
        self.factory = RequestFactory()
        self.enterContext(override_settings(WRITE_LOCK_TIMEOUT=0.05))

    def _view(self, request: HttpRequest) -> HttpResponse:
        if request.path == "/hold":
            self.entered.set()
            self.release.wait(5)
        return HttpResponse("ok")

    def _while_busy(self, request: HttpRequest) -> HttpResponse:
        holder = threading.Thread(target=self.middleware, args=(self.factory.post("/hold"),))
        holder.start()
        try:
            self.assertTrue(self.entered.wait(1))
            return self.middleware(request)
        finally:
            self.release.set()
            holder.join(5)

    def test_api_request_still_gets_json(self) -> None:
        """G2-01, S4, 7-cli-spec §7: /api/ 요청은 지금처럼 JSON 503 server_error 다."""
        response = self._while_busy(self.factory.post("/api/v1/categories"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Content-Type"].split(";")[0], "application/json")
        self.assertEqual(json.loads(response.content)["code"], "server_error")

    def test_screen_form_post_gets_html_error_page(self) -> None:
        """G2-01, S4: 화면 폼 POST 는 앱 이름을 머리글에 둔 HTML 오류 화면 503 이다."""
        response = self._while_busy(self.factory.post("/categories/new"))
        content = response.content.decode()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Content-Type"].split(";")[0], "text/html")
        self.assertRegex(content, r"<title>\s*잠시 뒤 다시 시도하세요")
        self.assertRegex(content, r"<h1>\s*잠시 뒤 다시 시도하세요\s*</h1>")
        self.assertRegex(content, r"""<p role="alert"[^>]*>[^<]+</p>""")
        self.assertIn(settings.APP_NAME, content)

    def test_htmx_request_gets_short_html_fragment(self) -> None:
        """G2-01, S4: htmx 요청은 base 없는 짧은 조각과 정확한 503 이다(app.js 가 알림을 띄운다)."""
        request = self.factory.post("/categories/new", headers={"HX-Request": "true"})
        response = self._while_busy(request)
        content = response.content.decode()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Content-Type"].split(";")[0], "text/html")
        self.assertNotIn("<html", content)
        self.assertRegex(content, r"""^<p role="alert"[^>]*>[^<]+</p>$""")
