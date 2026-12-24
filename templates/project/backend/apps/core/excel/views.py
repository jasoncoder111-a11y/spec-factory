"""엑셀 교환 HTTP 뷰 (T-17, F-16, API-C06~C09, AC-16.2~16.7, BR-25~27).

입력 검증·변환과 응답만 한다. 업무 규칙은 services, 조립(백업 함수·경로·시계)은 여기서 한다.
로컬 단일 사용자 앱이라 인증은 없다(docs 7-cli-spec §7, BR-24). 대신 상태를 바꾸는 요청은
CSRF 토큰을 요구하고, 업로드는 xlsx만·크기 상한 안에서만 받는다(7-cli-spec §7 공통 규칙).
"""

import platform
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers, status
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.domain import (
    IMPORT_SOURCE_PREFIX,
    BackupFailed,
    BusinessRuleViolation,
    ConflictChoices,
    ExcelForm,
    FormVersionMismatch,
    SheetData,
    UnreadableFile,
    export_filename,
)
from apps.core.excel.registry import get_form
from apps.core.excel.workbook import has_macro, read_import, write_export, write_issues
from apps.core.http import ErrorSerializer, csrf_denied, error_response
from apps.core.models import Backup, BaseRecord, ImportLog
from apps.core.selectors import find_import_log
from apps.core.services import (
    apply_import,
    create_backup,
    ensure_preview,
    preview_import,
    this_pc,
)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
RESOLUTIONS = ("file", "mine")
# updated_source 는 "import:" + 파일명이고 최대 255자라 파일명 길이를 그만큼 줄인다.
MAX_FILE_NAME = 255 - len(IMPORT_SOURCE_PREFIX)
STORED_UNREADABLE = "보관한 파일을 읽을 수 없습니다. 다른 파일로 다시 가져오세요."


@extend_schema_field(OpenApiTypes.BINARY)
class _UploadField(serializers.FileField):
    """올리는 파일. 기본 스키마는 응답용 주소(uri)라 파일 내용(binary)으로 적는다 (T-21)."""


class ImportUploadSerializer(serializers.Serializer):
    """API-C06 입력: xlsx 파일과 양식 이름 (T-17, AC-16.5)."""

    file = _UploadField()
    form = serializers.CharField(max_length=100)

    def validate_file(self, value: Any) -> Any:
        """T-17, 7-cli-spec §7: xlsx 확장자만, 크기 상한(EXCEL_UPLOAD_MAX_BYTES) 이하만.

        B20261221084755-03 A03-04: 파일명은 MAX_FILE_NAME 자까지만 받는다. 반영할 때
        updated_source 에 "import:" + 파일명을 적으므로 더 길면 저장하지 못한다.
        """
        if not str(value.name).lower().endswith(".xlsx"):
            raise serializers.ValidationError("xlsx 파일만 올릴 수 있습니다.")
        if len(str(value.name)) > MAX_FILE_NAME:
            raise serializers.ValidationError(
                f"파일 이름이 너무 깁니다. {MAX_FILE_NAME}자 이하로 바꿔 다시 올리세요."
            )
        if value.size > settings.EXCEL_UPLOAD_MAX_BYTES:
            limit = settings.EXCEL_UPLOAD_MAX_BYTES // (1024 * 1024)
            raise serializers.ValidationError(
                f"파일이 너무 큽니다. {limit}MB 이하만 올릴 수 있습니다."
            )
        return value

    def validate_form(self, value: str) -> ExcelForm:
        """T-17, API-C06: 등록된 양식만 받는다."""
        try:
            return get_form(value)
        except KeyError as error:
            raise serializers.ValidationError("등록되지 않은 양식입니다.") from error


class ImportApplySerializer(serializers.Serializer):
    """API-C07 입력: 행 번호 → 충돌 선택 file|mine (T-17, AC-16.4)."""

    resolutions = serializers.DictField(
        child=serializers.ChoiceField(choices=RESOLUTIONS), required=False
    )

    def validate_resolutions(self, value: dict[str, str]) -> dict[int, str]:
        """T-17, AC-16.4: 키는 엑셀 행 번호(정수)."""
        try:
            return {int(key): choice for key, choice in value.items()}
        except ValueError as error:
            raise serializers.ValidationError("키는 행 번호여야 합니다.") from error


class ImportLogSerializer(serializers.ModelSerializer):
    """API-C06·C07 응답: 가져오기 기록 (T-17, ERD §6 core_import_log)."""

    class Meta:
        model = ImportLog
        fields = [
            "id",
            "status",
            "file_name",
            "form_name",
            "form_version",
            "source_pc",
            "rows_total",
            "rows_added",
            "rows_updated",
            "rows_rejected",
            "rows_conflict",
            "backup_name",
        ]
        read_only_fields = fields


def _invalid(errors: Any) -> Response:
    """400 validation_error (T-17, docs 7-cli-spec §7)."""
    return error_response("validation_error", "입력 값을 확인하세요.", 400, fields=errors)


def _not_found() -> Response:
    """404 not_found (T-17, API-C07, API-C08)."""
    return error_response("not_found", "가져오기 기록이 없습니다.", 404)


def _stored_file(log_id: uuid.UUID) -> Path:
    """업로드 파일 보관 위치: 데이터 폴더/imports (T-17, API-C06·C07)."""
    return settings.DATA_DIR / "imports" / f"{log_id}.xlsx"


def _stored_sheet(log: ImportLog, form: ExcelForm) -> SheetData:
    """보관한 업로드 파일을 다시 읽는다 (T-17, API-C07).

    B20261221084755-03 A04-03: 파일이 없거나 깨졌거나 양식이 다르면 UnreadableFile 로 모아
    500 대신 400 validation_error 로 답하게 한다.
    """
    try:
        return read_import(_stored_file(log.id).read_bytes(), form)
    except (OSError, UnreadableFile, FormVersionMismatch) as error:
        raise UnreadableFile(STORED_UNREADABLE) from error


def _backup(reason: str) -> Backup:
    """반영 전 백업 함수 조립 (T-17, BR-25, AC-16.6)."""
    return create_backup(reason, settings.DATA_DIR, settings.APP_VERSION, timezone.now())


class ImportCreateView(APIView):
    """API-C06 xlsx 업로드 → 검증한 미리보기 (T-17, AC-16.2~16.5)."""

    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="API-C06",
        request=ImportUploadSerializer,
        responses={
            201: ImportLogSerializer,
            400: ErrorSerializer,
            403: ErrorSerializer,
            409: ErrorSerializer,
        },
        tags=["core"],
        extensions={"x-req": ["F-16"]},
    )
    def post(self, request: Request) -> Response:
        """T-17, API-C06: 반영하지 않고 미리보기 기록만 만든다."""
        denied = csrf_denied(request)
        if denied is not None:
            return denied
        given = ImportUploadSerializer(data=request.data)
        if not given.is_valid():
            return _invalid(given.errors)
        form: ExcelForm = given.validated_data["form"]
        upload = given.validated_data["file"]
        data = upload.read()
        if has_macro(data):
            return _invalid({"file": ["매크로가 든 파일(xlsm)은 올릴 수 없습니다."]})
        try:
            sheet = read_import(data, form)
        except FormVersionMismatch as error:
            return error_response("form_version_mismatch", str(error), 409)
        except UnreadableFile as error:
            return _invalid({"file": [str(error)]})
        log = preview_import(form, sheet, upload.name)
        path = _stored_file(log.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return Response(ImportLogSerializer(log).data, status=status.HTTP_201_CREATED)


class ImportApplyView(APIView):
    """API-C07 충돌 선택을 받아 반영, 반영 전 자동 백업 (T-17, AC-16.4, AC-16.6, BR-27)."""

    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        operation_id="API-C07",
        request=ImportApplySerializer,
        responses={
            200: ImportLogSerializer,
            400: ErrorSerializer,
            403: ErrorSerializer,
            404: ErrorSerializer,
            422: ErrorSerializer,
        },
        tags=["core"],
        extensions={"x-req": ["F-16"]},
    )
    def post(self, request: Request, id: uuid.UUID) -> Response:
        """T-17, API-C07: 미리보기 상태의 기록만 한 번 반영한다(BR-27).

        B20261221084755-03 A04-03: 상태를 먼저 보고, 보관 파일을 읽지 못하면 400 이다.
        """
        denied = csrf_denied(request)
        if denied is not None:
            return denied
        log = find_import_log(id)
        if log is None:
            return _not_found()
        given = ImportApplySerializer(data=request.data)
        if not given.is_valid():
            return _invalid(given.errors)
        form = get_form(log.form_name)
        choices = ConflictChoices(given.validated_data.get("resolutions", {}))
        try:
            ensure_preview(log)  # B20261221084755-03 A04-03: 파일을 읽기 전에 BR-27
            sheet = _stored_sheet(log, form)
            applied = apply_import(log, form, sheet, choices, _backup)
        except BusinessRuleViolation as error:
            return error_response("business_rule_violation", error.message, 422, br_id=error.br_id)
        except UnreadableFile as error:
            return error_response(
                "validation_error", str(error), 400, fields={"file": [str(error)]}
            )
        except BackupFailed as error:
            return error_response("server_error", str(error), 500)
        return Response(ImportLogSerializer(applied).data)


class ImportIssuesView(APIView):
    """API-C08 거부·충돌 행 오류 목록 내려받기 (T-17, AC-16.2)."""

    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="API-C08",
        responses={(200, XLSX): OpenApiTypes.BINARY, 404: ErrorSerializer},
        tags=["core"],
        extensions={"x-req": ["F-16"]},
    )
    def get(self, request: Request, id: uuid.UUID) -> HttpResponse:
        """T-17, API-C08: 오류 목록 xlsx."""
        log = find_import_log(id)
        if log is None:
            return _not_found()
        return _xlsx(write_issues(log), f"오류목록_{log.id}.xlsx")


def _xlsx(data: bytes, file_name: str) -> HttpResponse:
    """xlsx 첨부 응답 (T-17, AC-16.7)."""
    response = HttpResponse(data, content_type=XLSX)
    response["Content-Disposition"] = content_disposition_header(True, file_name)
    return response


def export_response(form: ExcelForm, rows: Iterable[BaseRecord]) -> HttpResponse:
    """고른 행을 양식대로 내보낸다 (API-C09, AC-16.7). G2-01 K-07: 이 설치의 ID 를 적는다."""
    pc = this_pc(settings.DATA_DIR, platform.node())
    data = write_export(form, rows, pc, timezone.now())
    return _xlsx(data, export_filename(form, timezone.localdate()))


def export_view(form: ExcelForm) -> Callable[[HttpRequest], HttpResponse]:
    """API-C09 업무 자원별 내보내기 뷰를 만든다 (T-17, AC-16.1, AC-16.7). 업무 앱 urls 가 연결."""

    def view(request: HttpRequest) -> HttpResponse:
        """T-17, API-C09: 전체 행을 양식대로 내보낸다. G2-01 K-07: 이 설치의 ID 를 적는다."""
        return export_response(form, form.model._default_manager.all())

    return require_GET(view)
