"""URL 설정 (T-16, T-17). 화면·API 경로는 업무 앱 작업에서 더한다."""

from django.urls import URLPattern, URLResolver, include, path

urlpatterns: list[URLPattern | URLResolver] = [
    # 공통 앱 정보·고지·백업 API (T-21, API-C01~C05)
    path("api/v1/core/", include("apps.core.api.urls")),
    # 공통 엑셀 가져오기 API (T-17, API-C06~C08)
    path("api/v1/core/", include("apps.core.excel.urls")),
]
