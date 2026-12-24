"""찍은 업무 API 가 함께 쓰는 틀: 오류 변환, CSRF, 검색 조건, 쪽, row_version 확인."""

import uuid
from typing import Any

from django.db.models import QuerySet
from django.middleware.csrf import get_token
from rest_framework import exceptions
from rest_framework.authentication import SessionAuthentication
from rest_framework.parsers import JSONParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.serializers import Serializer
from rest_framework.views import APIView

from apps.core.domain import BusinessRuleViolation
from apps.core.http import ErrorSerializer, error_response
from apps.core.models import BaseRecord

CONFLICT_MESSAGE = "다른 곳에서 이미 고쳤습니다. 새로 불러온 뒤 다시 저장하세요."


class VersionConflict(Exception):
    """row_version 이 다르다 (409 conflict)."""


def responses(success: Any, *errors: int, status: int = 200) -> dict[int, Any]:
    """스웨거에 적는 응답: 성공 하나와 Error 형식의 오류 코드들."""
    return {status: success, **dict.fromkeys(errors, ErrorSerializer)}


class BusinessAPIView(APIView):
    """업무 API 공통: JSON 입력, CSRF 확인, 스웨거 Error 형식."""

    parser_classes = [JSONParser]

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        """인증이 없어 DRF 가 CSRF 를 보지 않으므로 직접 확인한다. GET 은 통과한다."""
        super().initial(request, *args, **kwargs)
        SessionAuthentication().enforce_csrf(request)

    def handle_exception(self, exc: Exception) -> Response:
        """예외를 스웨거 Error 로 바꾼다. 나머지는 DRF 에 맡긴다."""
        if isinstance(exc, BusinessRuleViolation):
            return error_response("business_rule_violation", exc.message, 422, br_id=exc.br_id)
        if isinstance(exc, VersionConflict):
            return error_response("conflict", CONFLICT_MESSAGE, 409)
        if isinstance(exc, exceptions.NotFound):
            return error_response("not_found", str(exc.detail), 404)
        if isinstance(exc, exceptions.ValidationError):
            message = "입력 값을 확인하세요."
            return error_response("validation_error", message, 400, fields=exc.detail)
        if isinstance(exc, exceptions.ParseError | exceptions.UnsupportedMediaType):
            return error_response("validation_error", "JSON 형식이 아닙니다.", 400)
        if isinstance(exc, exceptions.PermissionDenied):
            message = "보안 토큰(CSRF)이 없거나 맞지 않습니다."
            return error_response("validation_error", message, 403)
        return super().handle_exception(exc)


def read_filters(request: Request, query_class: type[Serializer]) -> dict[str, Any]:
    """목록 검색 조건을 검사한다. 뒤이은 쓰기 요청이 쓸 CSRF 쿠키도 내려준다."""
    get_token(request)
    # QueryDict 를 그대로 넘기면 DRF 가 빠진 불리언을 False 로 읽는다.
    query = query_class(data=request.query_params.dict())
    query.is_valid(raise_exception=True)
    return query.validated_data


def page_of(rows: QuerySet[Any], filters: dict[str, Any]) -> dict[str, Any]:
    """전체 행 수와 요청한 쪽. 아주 큰 쪽 번호는 SQLite 정수 범위를 넘으므로 조회하지 않는다."""
    count, size = rows.count(), filters["page_size"]
    start = (filters["page"] - 1) * size
    return {"count": count, "results": rows[start : start + size] if start < count else []}


def validated(request: Request, input_class: type[Serializer]) -> dict[str, Any]:
    """입력 본문을 검사해 돌려준다."""
    given = input_class(data=request.data)
    given.is_valid(raise_exception=True)
    return given.validated_data


def find_row[T: BaseRecord](rows: QuerySet[T], pk: uuid.UUID, missing: str) -> T:
    """삭제 표시되지 않은 행. 없으면 404."""
    row = rows.filter(pk=pk, is_deleted=False).first()
    if row is None:
        raise exceptions.NotFound(missing)
    return row


def changes_of(request: Request, input_class: type[Serializer], row: BaseRecord) -> dict[str, Any]:
    """PATCH 입력. row_version 이 다르면 409. 직접 고친 행의 출처는 manual 이다."""
    changes = validated(request, input_class)
    if changes.pop("row_version") != row.row_version:
        raise VersionConflict
    return {**changes, "updated_source": "manual"}
