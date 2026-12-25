"""찍은 엑셀 양식이 함께 쓰는 열과 행 쓰기. 업무 앱의 excel.py 는 열 대응만 적는다."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any

from django.core.exceptions import ValidationError
from rest_framework.serializers import Serializer

from apps.core.domain import BusinessRuleViolation, Column
from apps.core.models import BaseRecord

Write = Callable[[BaseRecord, dict[str, Any]], None]


def _text(value: object) -> str:
    """화면 입력처럼 앞뒤 공백을 뗀다. xlsx 는 CRLF 를 지키지 못하므로 LF 로 맞춘다."""
    return "" if value is None else str(value).replace("\r\n", "\n").strip()


def text(header: str, field: str) -> Column:
    """글자 열."""
    return Column(header, field, from_cell=_text)


def number(header: str, field: str) -> Column:
    """정수 열. 소수와 글자는 잘라 내지 않고 오류로 본다."""

    def from_cell(cell: object) -> int | None:
        shown = _text(cell)
        if not shown:
            return None
        try:
            value = float(shown)
        except ValueError:
            value = 0.5
        if isinstance(cell, bool) or not value.is_integer():
            raise ValueError(f"{header} 열에는 정수를 적으세요.")
        return int(value)

    return Column(header, field, from_cell=from_cell)


def clock(header: str, field: str) -> Column:
    """시각 열. 시각 칸과 9:30 처럼 적은 글자를 받는다."""

    def from_cell(cell: object) -> time | None:
        shown = _text(cell)
        if not shown:
            return None
        if isinstance(cell, time):
            return cell
        # fromisoformat 은 24:00 을 말없이 00:00 으로 바꾸므로 쓰지 않는다.
        for shape in ("%H:%M", "%H:%M:%S") if isinstance(cell, str) else ():
            try:
                return datetime.strptime(shown, shape).time()
            except ValueError:
                continue
        raise ValueError(f"{header} 열에는 09:30 같은 시각을 적으세요.")

    return Column(header, field, from_cell=from_cell)


def choice(header: str, field: str, choices: Iterable[tuple[Any, Any]]) -> Column:
    """값을 표시 이름으로 적는 열. 모르는 이름과 빈 칸은 오류다."""
    labels = {value: str(label) for value, label in choices}
    values = {label: value for value, label in labels.items()}

    def to_cell(record: Any) -> str:
        return labels[getattr(record, field)]

    def from_cell(cell: object) -> object:
        label = _text(cell)
        if label not in values:
            raise ValueError(f"{header} 열에는 {', '.join(values)} 중 하나를 적으세요.")
        return values[label]

    return Column(header, field, to_cell, from_cell)


def yes_no(header: str, field: str) -> Column:
    """참·거짓을 예·아니오로 적는 열."""
    return choice(header, field, ((True, "예"), (False, "아니오")))


@dataclass(frozen=True)
class Reference(Column):
    """외래 키 열. 사람이 읽는 키로 적고, 그런 키가 없는 자료는 id 로 적는다."""

    from_cell: Callable[[object], object] | None = _text
    target: type[BaseRecord] | None = None
    key: str = "id"
    required: bool = True

    def read(self, record: BaseRecord) -> object:
        """가리키는 행의 키. 빈 외래 키는 빈 칸이다."""
        if self.key == "id":
            return _text(getattr(record, f"{self.field}_id"))
        found = getattr(record, self.field)
        return "" if found is None else _text(getattr(found, self.key))

    def holds(self, record: BaseRecord, value: object) -> bool:
        """파일의 키가 지금 가리키는 행의 키와 같은가."""
        return self.read(record) == _text(value)

    def find(self, value: object, deleted_too: bool) -> BaseRecord | None:
        """키로 행을 찾는다. 삭제된 행은 삭제된 행만 가리킬 수 있다."""
        shown = _text(value)
        if self.target is None or (not shown and not self.required):
            return None
        try:
            found = self.target._default_manager.filter(**{self.key: shown}).first()
        except ValueError, ValidationError:
            found = None
        if found is None or (found.is_deleted and not deleted_too):
            raise BusinessRuleViolation("", f"{self.header}: 없는 값입니다: {shown or '빈 칸'}")
        return found


def refuse(instance: BaseRecord, values: dict[str, Any]) -> None:
    """내보내기만 하는 양식."""
    raise BusinessRuleViolation("", "이 양식은 내보내기만 합니다.")


def writer(
    columns: Sequence[Column],
    serializer: type[Serializer],
    create: Callable[..., BaseRecord],
    update: Callable[..., BaseRecord],
) -> Write:
    """한 행을 화면과 같은 검사와 쓰기 함수로 등록하거나, 바뀐 값만 고친다."""

    def write(instance: BaseRecord, values: dict[str, Any]) -> None:
        source, model = instance.updated_source, type(instance)
        if instance._state.adding:
            given = _checked(columns, serializer, values, values)
            create(**given, id=instance.id, updated_source=source)
            return
        # core 가 row_version 을 미리 올린 instance 대신 새로 읽은 행을 고친다.
        stored = model._default_manager.get(pk=instance.pk)
        changed = {
            c.field: values[c.field] for c in columns if not c.holds(stored, values[c.field])
        }
        if changed:
            given = _checked(columns, serializer, changed, values)
            update(stored, **given, updated_source=source)

    return write


def _checked(
    columns: Sequence[Column],
    serializer: type[Serializer],
    given: Mapping[str, Any],
    row: Mapping[str, Any],
) -> dict[str, Any]:
    """형식·필수·길이는 화면의 입력 검사로, 외래 키는 키로 찾아서 본다."""
    references = {c.field: c for c in columns if isinstance(c, Reference) and c.field in given}
    plain = {name: value for name, value in given.items() if name not in references}
    form = serializer(data={**plain, "row_version": 0}, partial=True)
    if not form.is_valid():
        headers = {c.field: c.header for c in columns}
        reasons = [
            f"{headers.get(name, name)}: {' '.join(str(e) for e in errors)}"
            for name, errors in form.errors.items()
        ]
        raise BusinessRuleViolation("", " / ".join(reasons))
    found = {
        name: column.find(given[name], bool(row.get("is_deleted")))
        for name, column in references.items()
    }
    return {name: form.validated_data[name] for name in plain} | found
