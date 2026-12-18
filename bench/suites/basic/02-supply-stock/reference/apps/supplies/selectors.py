"""소모품 조회 — 참고 구현."""

from django.db.models import F, QuerySet

from apps.supplies.models import StockMovement, Supply


def supplies(include_inactive: bool, below_safety: bool) -> QuerySet[Supply]:
    queryset = Supply.objects.order_by("code")
    if not include_inactive:
        queryset = queryset.filter(is_active=True)
    if below_safety:
        queryset = queryset.filter(quantity__lt=F("safety_stock"))
    return queryset


def movements(supply: Supply) -> QuerySet[StockMovement]:
    return supply.movements.order_by("-created_at", "-pk")
