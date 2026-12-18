"""소모품 DRF 어댑터 — 참고 구현."""

from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from apps.supplies import selectors, services
from apps.supplies.models import StockMovement, Supply


class SupplySerializer(serializers.ModelSerializer):
    below_safety = serializers.SerializerMethodField()

    class Meta:
        model = Supply
        fields = ["id", "code", "name", "unit", "quantity", "safety_stock", "is_active",
                  "below_safety"]  # fmt: skip
        read_only_fields = ["id", "quantity"]

    def get_below_safety(self, obj: Supply) -> bool:
        return obj.quantity < obj.safety_stock

    def validate_name(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("이름을 입력하세요.")
        return value

    def validate_code(self, value: str) -> str:
        if self.instance is not None and value != self.instance.code:
            raise serializers.ValidationError("코드는 바꿀 수 없습니다.")
        return value


class MoveSerializer(serializers.Serializer):
    amount = serializers.IntegerField()
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class MovementSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockMovement
        fields = ["id", "kind", "amount", "note", "created_at"]


def _flag(request: Request, name: str) -> bool:
    return request.query_params.get(name, "").lower() == "true"


class SupplyViewSet(mixins.CreateModelMixin, mixins.RetrieveModelMixin,
                    mixins.UpdateModelMixin, mixins.ListModelMixin,
                    viewsets.GenericViewSet):  # fmt: skip
    serializer_class = SupplySerializer
    queryset = Supply.objects.all()
    http_method_names = ["get", "post", "patch", "delete"]

    def get_queryset(self):
        if self.action == "list":
            return selectors.supplies(
                _flag(self.request, "include_inactive"), _flag(self.request, "below_safety")
            )
        return Supply.objects.all()

    def destroy(self, request: Request, *args, **kwargs) -> Response:
        return self.http_method_not_allowed(request)

    def _move(self, request: Request, func) -> Response:
        supply = self.get_object()
        data = MoveSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        updated = func(supply.pk, data.validated_data["amount"], data.validated_data["note"])
        return Response(SupplySerializer(updated).data)

    @action(detail=True, methods=["post"])
    def receive(self, request: Request, pk: str | None = None) -> Response:
        return self._move(request, services.receive)

    @action(detail=True, methods=["post"])
    def issue(self, request: Request, pk: str | None = None) -> Response:
        return self._move(request, services.issue)

    @action(detail=True, methods=["get"])
    def movements(self, request: Request, pk: str | None = None) -> Response:
        items = selectors.movements(self.get_object())
        return Response(MovementSerializer(items, many=True).data)
