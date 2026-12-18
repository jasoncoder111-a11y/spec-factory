"""URL. 업무 앱의 API 는 apps/supplies/urls.py 에 두고 여기서 /api/ 아래로 붙인다."""

from django.urls import include, path

urlpatterns = [
    path("api/", include("apps.supplies.urls")),
]
