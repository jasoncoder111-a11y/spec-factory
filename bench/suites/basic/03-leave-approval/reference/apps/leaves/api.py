"""휴가 DRF 어댑터 — 참고 구현."""

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.utils import timezone
from rest_framework import exceptions, mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.leaves import selectors, services
from apps.leaves.models import LeaveRequest


class LeaveSerializer(serializers.ModelSerializer):
    approver = serializers.PrimaryKeyRelatedField(queryset=User.objects.all())

    class Meta:
        model = LeaveRequest
        fields = ["id", "applicant", "approver", "start_date", "end_date", "days", "reason",
                  "status", "reject_reason", "decided_at"]  # fmt: skip
        read_only_fields = ["id", "applicant", "days", "status", "reject_reason", "decided_at"]

    def validate_reason(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("사유를 입력하세요.")
        return value


class RejectSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=200, allow_blank=True, trim_whitespace=False)


class LeaveViewSet(mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                   viewsets.GenericViewSet):  # fmt: skip
    serializer_class = LeaveSerializer

    def get_queryset(self):
        queryset = selectors.visible_requests(self.request.user)
        status = self.request.query_params.get("status")
        if self.action == "list" and status:
            queryset = queryset.filter(status=status)
        return queryset

    def create(self, request: Request, *args, **kwargs) -> Response:
        data = LeaveSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        leave = services.apply(request.user, v["approver"], v["start_date"], v["end_date"],
                               v["reason"])  # fmt: skip
        return Response(LeaveSerializer(leave).data, status=201)

    def _run(self, func, *args) -> Response:
        try:
            leave = func(self.get_object(), self.request.user, *args)
        except DjangoPermissionDenied as exc:
            raise exceptions.PermissionDenied() from exc
        return Response(LeaveSerializer(leave).data)

    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        return self._run(services.approve)

    @action(detail=True, methods=["post"])
    def reject(self, request: Request, pk: str | None = None) -> Response:
        data = RejectSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return self._run(services.reject, data.validated_data["reason"])

    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        return self._run(services.cancel)


class YearSerializer(serializers.Serializer):
    year = serializers.IntegerField(required=False)


class BalanceView(APIView):
    def get(self, request: Request) -> Response:
        data = YearSerializer(data=request.query_params)
        data.is_valid(raise_exception=True)
        year = data.validated_data.get("year", timezone.localdate().year)
        b = selectors.balance(request.user, year)
        return Response({"year": b.year, "granted": b.granted, "used": b.used,
                         "pending": b.pending, "remaining": b.remaining})  # fmt: skip
