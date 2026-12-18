"""URL 설정 (T-16). 화면·API 경로는 업무 앱 작업에서 더한다."""

from django.urls import URLPattern, URLResolver

urlpatterns: list[URLPattern | URLResolver] = []
