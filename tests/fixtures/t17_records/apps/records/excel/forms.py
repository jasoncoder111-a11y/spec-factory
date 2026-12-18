"""시험용 엑셀 양식 정의 (T-17, F-16)."""

from apps.core.domain import Column, ExcelForm
from apps.records.models import Record
from apps.records.services import write_record

RECORD_FORM = ExcelForm(
    name="records",
    title="수강기록",
    version=1,
    model=Record,
    columns=(
        Column("사번", "employee_no"),
        Column("이름", "employee_name"),
        Column("시작일", "start_date"),
        Column("종료일", "end_date"),
        Column("삭제", "is_deleted"),
    ),
    write=write_record,
)
