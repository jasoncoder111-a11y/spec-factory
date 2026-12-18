"""소모품 입출고 (BR-11~BR-13) — 참고 구현."""

from uuid import UUID

from django.db import transaction

from apps.core.domain import BusinessRuleViolation
from apps.supplies.models import StockMovement, Supply


def _move(supply_id: UUID, kind: str, amount: int, note: str) -> Supply:
    if amount < 1:
        raise BusinessRuleViolation("BR-11", "입출고 수량은 1 이상이어야 합니다.")
    with transaction.atomic():
        supply = Supply.objects.select_for_update().get(pk=supply_id)
        if not supply.is_active:
            raise BusinessRuleViolation("BR-13", "사용 중지된 품목입니다.")
        delta = amount if kind == StockMovement.Kind.IN else -amount
        if supply.quantity + delta < 0:
            raise BusinessRuleViolation("BR-12", "출고 수량이 재고보다 많습니다.")
        supply.quantity += delta
        supply.save(update_fields=["quantity", "updated_at"])
        StockMovement.objects.create(supply=supply, kind=kind, amount=amount, note=note)
    return supply


def receive(supply_id: UUID, amount: int, note: str = "") -> Supply:
    return _move(supply_id, StockMovement.Kind.IN, amount, note)


def issue(supply_id: UUID, amount: int, note: str = "") -> Supply:
    return _move(supply_id, StockMovement.Kind.OUT, amount, note)
