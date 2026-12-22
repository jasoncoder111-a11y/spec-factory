"""시험용 수강 기록 모델 (T-17)."""

from django.db import models

from apps.core.models import BaseRecord


class Record(BaseRecord):
    """ENT-02 수강 기록. 관련: FR-03, BR-02, BR-03."""

    employee_no = models.CharField(max_length=20)
    employee_name = models.CharField(max_length=50)
    start_date = models.DateField()
    end_date = models.DateField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="br02_end_after_start",
            ),
        ]
