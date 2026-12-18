"""엑셀 가져오기 API 경로 (T-17, API-C06~C08). config/urls.py 가 api/v1/core/ 아래에 둔다."""

from django.urls import path

from apps.core.excel.views import ImportApplyView, ImportCreateView, ImportIssuesView

urlpatterns = [
    path("imports", ImportCreateView.as_view(), name="core-import-create"),
    path("imports/<uuid:id>/apply", ImportApplyView.as_view(), name="core-import-apply"),
    path("imports/<uuid:id>/issues.xlsx", ImportIssuesView.as_view(), name="core-import-issues"),
]
