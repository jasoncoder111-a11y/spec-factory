"""시험용 쓰기 함수 (T-17). 화면 입력과 엑셀 반영이 같은 함수를 쓴다."""

from typing import Any

from apps.core.domain import BusinessRuleViolation
from apps.records.models import Record


def write_record(instance: Record, values: dict[str, Any]) -> None:
    """값을 넣고 BR-02(종료일 >= 시작일)·BR-03(같은 사번·시작일은 하나)을 검사한 뒤 저장한다."""
    for field, value in values.items():
        setattr(instance, field, value)
    if instance.end_date < instance.start_date:
        raise BusinessRuleViolation("BR-02", "종료일은 시작일보다 빠를 수 없습니다.")
    if not instance.is_deleted and _same_key_exists(instance):
        raise BusinessRuleViolation("BR-03", "같은 사번·시작일의 기록이 이미 있습니다.")
    instance.save()


def _same_key_exists(instance: Record) -> bool:
    """삭제하지 않은 다른 기록 가운데 사번·시작일이 같은 것이 있다 (BR-03, 시험용 키)."""
    others = Record.objects.filter(
        employee_no=instance.employee_no, start_date=instance.start_date, is_deleted=False
    )
    return others.exclude(id=instance.id).exists()
