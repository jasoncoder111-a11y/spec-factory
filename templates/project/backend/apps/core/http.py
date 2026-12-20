"""공통 API 의 오류 응답과 CSRF 확인 (T-17, docs 7-cli-spec §7). excel 과 api 어댑터가 함께 쓴다."""

from typing import Any

from rest_framework import exceptions, serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.request import Request
from rest_framework.response import Response

ERROR_CODES = (
    "validation_error",
    "business_rule_violation",
    "form_version_mismatch",
    "conflict",
    "not_found",
    "server_error",
)


class ErrorSerializer(serializers.Serializer):
    """공통 오류 형식 (T-17, docs 7-cli-spec §7)."""

    code = serializers.ChoiceField(choices=ERROR_CODES)
    message = serializers.CharField()
    br_id = serializers.CharField(allow_null=True, required=False)
    # 오류 응답의 필드 이름이 fields 다 (7-cli-spec §7). Serializer.fields 와 이름이 겹친다.
    fields = serializers.DictField(  # type: ignore[assignment]
        child=serializers.ListField(child=serializers.CharField()), required=False
    )


def error_response(code: str, message: str, http_status: int, **extra: Any) -> Response:
    """공통 오류 응답 (T-17, docs 7-cli-spec §7)."""
    return Response({"code": code, "message": message, **extra}, status=http_status)


def csrf_denied(request: Request) -> Response | None:
    """상태를 바꾸는 요청의 CSRF 토큰 확인 (T-17, 7-cli-spec §7). 인증이 없어 직접 검사한다."""
    try:
        # DRF 스텁은 Request 를 적지만 CSRF 검사는 원래 HttpRequest 로 한다.
        SessionAuthentication().enforce_csrf(request._request)  # type: ignore[arg-type]
    except exceptions.PermissionDenied:
        return error_response("validation_error", "보안 토큰(CSRF)이 없거나 맞지 않습니다.", 403)
    return None
