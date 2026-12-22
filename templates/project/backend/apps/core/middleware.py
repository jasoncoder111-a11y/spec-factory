"""쓰기 요청을 한 번에 하나만 처리하는 미들웨어 (B20261221084755-01, A05-02).

되돌리기는 DB 파일 전체를 백업 내용으로 바꾼다. "되돌리기 전 백업"과 바꾸기 사이에 다른 탭의
쓰기가 끼면 그 쓰기는 백업에도 남지 않고 바꾼 DB 에도 없어 사라진다. 이 앱은 런처마다 프로세스
하나로 돌므로 프로세스 안의 잠금 하나로 쓰기 요청(GET·HEAD·OPTIONS 밖)을 줄 세운다.
읽기 요청은 막지 않는다. 기다림이 WRITE_LOCK_TIMEOUT 초를 넘으면 503 으로 답한다.
G2-01 S4: /api/ 요청은 server_error JSON, 화면 요청은 HTML 오류 화면(htmx 는 짧은 조각)이다.
"""

import threading
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils.html import format_html

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
DEFAULT_TIMEOUT = 60
BUSY_MESSAGE = "다른 작업이 끝나지 않아 처리하지 못했습니다. 잠시 뒤 다시 하세요."
API_PREFIX = "/api/"
BUSY_STATUS = 503

_write_lock = threading.Lock()


class WriteLockMiddleware:
    """쓰기 요청을 프로세스 잠금 하나로 차례대로 처리한다 (B20261221084755-01, A05-02)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.method in SAFE_METHODS:
            return self.get_response(request)
        # 테스트가 설정을 바꿀 수 있도록 요청마다 읽는다.
        timeout = float(getattr(settings, "WRITE_LOCK_TIMEOUT", DEFAULT_TIMEOUT))
        if not _write_lock.acquire(timeout=timeout):
            return busy_response(request)
        try:
            return self.get_response(request)
        finally:
            _write_lock.release()


def busy_response(request: HttpRequest) -> HttpResponse:
    """잠금을 기다리다 시간이 지난 요청의 503 (A05-02, G2-01 S4).

    API 는 공통 오류 형식(7-cli-spec §7), 화면 폼은 503.html, htmx 는 조각만 준다.
    503.html 은 업무 화면의 base.html 없이도 그려지는 독립 화면이다.
    """
    if request.path_info.startswith(API_PREFIX):
        body = {"code": "server_error", "message": BUSY_MESSAGE}
        return JsonResponse(body, status=BUSY_STATUS)
    if request.headers.get("HX-Request") == "true":
        fragment = format_html('<p role="alert" class="error">{}</p>', BUSY_MESSAGE)
        return HttpResponse(fragment, status=BUSY_STATUS)
    context = {
        "app_name": settings.APP_NAME,
        "app_version": settings.APP_VERSION,
        "message": BUSY_MESSAGE,
    }
    return render(request, "503.html", context, status=BUSY_STATUS)
