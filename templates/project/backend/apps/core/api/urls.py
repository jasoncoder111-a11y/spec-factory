"""앱 정보·고지·백업 API 경로 (T-21, API-C01~C05). config/urls.py 가 api/v1/core/ 아래에 둔다."""

from django.urls import path

from apps.core.api.views import BackupListView, InfoView, NoticeListView, RestoreView

urlpatterns = [
    path("info", InfoView.as_view(), name="core-info"),
    path("notices", NoticeListView.as_view(), name="core-notices"),
    path("backups", BackupListView.as_view(), name="core-backups"),
    path("backups/<uuid:id>/restore", RestoreView.as_view(), name="core-backup-restore"),
]
