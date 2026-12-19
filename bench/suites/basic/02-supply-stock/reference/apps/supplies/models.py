"""소모품 재고 모델 — 참고 구현."""

import uuid

from django.core.validators import MinValueValidator, RegexValidator
from django.db import models

CODE_PATTERN = r"^[A-Z0-9-]{3,20}$"


class Supply(models.Model):
    class Unit(models.TextChoices):
        EA = "EA"
        BOX = "BOX"
        SET = "SET"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=20, unique=True, validators=[RegexValidator(CODE_PATTERN)])
    name = models.CharField(max_length=100)
    unit = models.CharField(max_length=3, choices=Unit.choices)
    quantity = models.IntegerField(default=0)
    safety_stock = models.IntegerField(default=0, validators=[MinValueValidator(0)])
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gte=0), name="supply_quantity_gte_0"),
            models.CheckConstraint(
                condition=models.Q(safety_stock__gte=0), name="supply_safety_stock_gte_0"
            ),
        ]


class StockMovement(models.Model):
    class Kind(models.TextChoices):
        IN = "IN"
        OUT = "OUT"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supply = models.ForeignKey(Supply, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=3, choices=Kind.choices)
    amount = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
