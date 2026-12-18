"""공통 API 오류 봉투 (고치지 않는다).

- 업무 규칙 위반   409 {"code": "business_rule", "rule": "BR-xx", "message": ...}
- 입력 검증 실패   400 {"code": "validation_error", "fields": {필드: [문구, ...]}}
- 없음             404 {"code": "not_found"}
- 로그인 안 함     403 {"code": "not_authenticated"}
- 권한 없음        403 {"code": "permission_denied"}
- 허용 안 된 메서드 405 {"code": "method_not_allowed"}
"""

from typing import Any

from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_handler

from apps.core.domain import BusinessRuleViolation

_CODES = {
    exceptions.NotAuthenticated: "not_authenticated",
    exceptions.AuthenticationFailed: "not_authenticated",
    exceptions.PermissionDenied: "permission_denied",
    exceptions.NotFound: "not_found",
    exceptions.MethodNotAllowed: "method_not_allowed",
}


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    if isinstance(exc, BusinessRuleViolation):
        body = {"code": "business_rule", "rule": exc.rule, "message": exc.message}
        return Response(body, status=status.HTTP_409_CONFLICT)
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    response = drf_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, exceptions.ValidationError):
        fields = exc.detail if isinstance(exc.detail, dict) else {"non_field_errors": exc.detail}
        response.data = {"code": "validation_error", "fields": fields}
        return response
    code = next((c for cls, c in _CODES.items() if isinstance(exc, cls)), "error")
    response.data = {"code": code}
    return response
