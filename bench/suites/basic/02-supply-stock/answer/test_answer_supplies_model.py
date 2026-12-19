"""정답 테스트: 소모품 모델·서비스 (task.md 모델, BR-11~BR-13). 에이전트에게 보이지 않는다."""

import uuid

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from apps.core.domain import BusinessRuleViolation
from apps.supplies import services
from apps.supplies.models import StockMovement, Supply

pytestmark = pytest.mark.django_db


def supply(**extra):
    values = {"code": "PEN-01", "name": "볼펜", "unit": "EA", **extra}
    return Supply.objects.create(**values)


def rule_of(func, *args):
    with pytest.raises(BusinessRuleViolation) as info:
        func(*args)
    return info.value.rule


def test_migrations_match_models():
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)


def test_supply_defaults_and_uuid_key():
    item = supply()
    assert isinstance(item.pk, uuid.UUID)
    assert (item.quantity, item.safety_stock, item.is_active) == (0, 0, True)
    assert item.created_at is not None and item.updated_at is not None


def test_quantity_check_constraint_in_database():
    item = supply()
    with pytest.raises(IntegrityError), transaction.atomic():
        Supply.objects.filter(pk=item.pk).update(quantity=-1)
    names = {c.name for c in Supply._meta.constraints}
    assert "supply_quantity_gte_0" in names


def test_code_is_unique_in_database():
    supply()
    with pytest.raises(IntegrityError), transaction.atomic():
        supply(name="다른 볼펜")


def test_movement_protects_supply():
    item = services.receive(supply().pk, 3)
    assert isinstance(item.movements.get().pk, uuid.UUID)
    with pytest.raises(ProtectedError):
        item.delete()


def test_receive_adds_stock_and_records_movement():
    item = supply()
    result = services.receive(item.pk, 5, "정기 입고")
    assert isinstance(result, Supply) and result.quantity == 5
    item.refresh_from_db()
    assert item.quantity == 5
    move = StockMovement.objects.get(supply=item)
    assert (move.kind, move.amount, move.note) == ("IN", 5, "정기 입고")


def test_issue_subtracts_stock_down_to_zero():
    item = supply()
    services.receive(item.pk, 5)
    assert services.issue(item.pk, 5).quantity == 0
    kinds = sorted(item.movements.values_list("kind", flat=True))
    assert kinds == ["IN", "OUT"]
    assert item.movements.get(kind="OUT").note == ""


@pytest.mark.parametrize("amount", [0, -3])
def test_amount_below_one_is_br11(amount):
    item = supply()
    assert rule_of(services.receive, item.pk, amount) == "BR-11"
    assert rule_of(services.issue, item.pk, amount) == "BR-11"
    assert StockMovement.objects.count() == 0


def test_issue_over_stock_is_br12_and_changes_nothing():
    item = supply()
    services.receive(item.pk, 2)
    assert rule_of(services.issue, item.pk, 3) == "BR-12"
    item.refresh_from_db()
    assert item.quantity == 2
    assert item.movements.count() == 1


def test_inactive_supply_is_br13():
    item = supply(is_active=False)
    assert rule_of(services.receive, item.pk, 1) == "BR-13"
    assert rule_of(services.issue, item.pk, 1) == "BR-13"


def test_rule_order_br11_then_br13_then_br12():
    item = supply(is_active=False)
    assert rule_of(services.issue, item.pk, 0) == "BR-11"
    assert rule_of(services.issue, item.pk, 99) == "BR-13"


def test_unknown_supply_raises_does_not_exist():
    with pytest.raises(Supply.DoesNotExist):
        services.receive(uuid.uuid4(), 1)
