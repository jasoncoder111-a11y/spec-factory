"""시험용 쓰기 함수 (T-17). 화면 입력과 엑셀 반영이 같은 함수를 쓴다."""

from typing import Any

from apps.core.domain import BusinessRuleViolation
from apps.records.models import Record


def write_record(instance: Record, values: dict[str, Any]) -> None:
    """값을 넣고 BR-02(종료일 >= 시작일)를 검사한 뒤 저장한다."""
    for field, value in values.items():
        setattr(instance, field, value)
    if instance.end_date < instance.start_date:
        raise BusinessRuleViolation("BR-02", "종료일은 시작일보다 빠를 수 없습니다.")
    instance.save()
