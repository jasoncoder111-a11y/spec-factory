"""앱 정보·오픈소스 고지·백업 HTTP 뷰 (T-21, F-15, F-17, API-C01~C05, AC-15.7, AC-17.4).

입력 확인과 응답만 한다. 설정·경로·시계는 여기서 services 에 넘긴다(의존성 역전).
"""

import uuid

from django.conf import settings
from django.middleware.csrf import get_token
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.domain import BackupFailed, NoticesUnreadable, RestoreFailed
from apps.core.http import ErrorSerializer, csrf_denied, error_response
from apps.core.models import AppInfo, Backup
from apps.core.selectors import current_app_info, find_backup, list_backups, read_notices
from apps.core.services import create_backup, restore_backup

NO_APP_INFO = "앱 정보가 아직 기록되지 않았습니다. 앱을 다시 시작하세요."


class AppInfoSerializer(serializers.ModelSerializer):
    """API-C01 응답 (T-21, ERD §6 core_app_info)."""

    class Meta:
        model = AppInfo
        fields = [
            "app_version",
            "commit_sha",
            "bundle_sha256",
            "schema_version",
            "form_version",
            "installed_at",
        ]


class NoticeSerializer(serializers.Serializer):
    """API-C02 응답: 오픈소스 고지 한 줄 (T-21, AC-17.4)."""

    name = serializers.CharField()
    version = serializers.CharField()
    license = serializers.CharField()
    text = serializers.CharField(required=False)


class BackupSerializer(serializers.ModelSerializer):
    """API-C03~C05 응답 (T-21, ERD §6 core_backup)."""

    class Meta:
        model = Backup
        fields = [
            "id",
            "created_at",
            "file_name",
            "reason",
            "app_version",
            "size_bytes",
            "sha256",
        ]


class InfoView(APIView):
    """API-C01 앱 버전·커밋·묶음 해시·스키마 버전·양식 버전 (T-21, AC-17.4)."""

    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="API-C01",
        responses=AppInfoSerializer,
        tags=["core"],
        extensions={"x-req": ["F-17"]},
    )
    def get(self, request: Request) -> Response:
        """T-21, API-C01: 실행 중인 앱의 정보. G2-01 A06-04: 시작 때 기록한 행을 읽기만 한다."""
        info = current_app_info()
        if info is None:
            return error_response("server_error", NO_APP_INFO, 500)
        return Response(AppInfoSerializer(info).data)


class NoticeListView(APIView):
    """API-C02 오픈소스 고지 목록 (T-21, AC-17.4)."""

    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="API-C02",
        responses=NoticeSerializer(many=True),
        tags=["core"],
        extensions={"x-req": ["F-17"]},
    )
    def get(self, request: Request) -> Response:
        """T-21, API-C02: 고지 파일의 내용. G2-01 A11-03: 깨진 파일은 공통 오류 형식으로 답한다."""
        try:
            notices = read_notices(settings.NOTICES_FILE)
        except NoticesUnreadable as error:
            return error_response("server_error", str(error), 500)
        return Response(NoticeSerializer(notices, many=True).data)


class BackupListView(APIView):
    """API-C03 백업 목록, API-C04 수동 백업 (T-21, AC-15.7)."""

    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="API-C03",
        responses=BackupSerializer(many=True),
        tags=["core"],
        extensions={"x-req": ["F-15"]},
    )
    def get(self, request: Request) -> Response:
        """T-21, API-C03: 최근 것부터. 뒤이은 백업 요청이 쓸 CSRF 쿠키도 내려준다."""
        get_token(request)
        return Response(BackupSerializer(list_backups(), many=True).data)

    @extend_schema(
        operation_id="API-C04",
        request=None,
        responses={201: BackupSerializer, 403: ErrorSerializer},
        tags=["core"],
        extensions={"x-req": ["F-15"]},
    )
    def post(self, request: Request) -> Response:
        """T-21, API-C04: 지금 상태를 백업한다."""
        denied = csrf_denied(request)
        if denied is not None:
            return denied
        try:
            item = create_backup(
                Backup.Reason.MANUAL, settings.DATA_DIR, settings.APP_VERSION, timezone.now()
            )
        except BackupFailed as error:
            return error_response("server_error", str(error), 500)
        return Response(BackupSerializer(item).data, status=201)


class RestoreView(APIView):
    """API-C05 되돌리기. 지금 상태를 먼저 백업한다 (T-21, AC-15.7)."""

    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="API-C05",
        request=None,
        responses={200: BackupSerializer, 403: ErrorSerializer, 404: ErrorSerializer},
        tags=["core"],
        extensions={"x-req": ["F-15"]},
    )
    def post(self, request: Request, id: uuid.UUID) -> Response:
        """T-21, API-C05: 되돌리기 전에 만든 백업을 돌려준다."""
        denied = csrf_denied(request)
        if denied is not None:
            return denied
        item = find_backup(id)
        if item is None:
            return error_response("not_found", "백업이 없습니다.", 404)
        try:
            before = restore_backup(item, settings.DATA_DIR, settings.APP_VERSION, timezone.now())
        except RestoreFailed as error:
            return error_response("server_error", str(error), 500)
        return Response(BackupSerializer(before).data)
