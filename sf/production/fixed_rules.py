"""늘 같은 모양의 업무 규칙을 알아보고 찍는다. AI를 쓰지 않는다.

명세 문장이 아래 모양과 정확히 맞을 때만 찍는다. 조금이라도 다르면 빈칸(rules.py)으로 남긴다.
- 파생 값: "삭제 표시 안 된 [상태] <자료> 수"
- 규칙: "삭제 표시 안 된 [상태] <자료>이 있는 <이 자료>은 삭제 표시할 수 없다"
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from sf.production.blueprint import Derived, Entity, Rule

_COUNT_RE = re.compile(r"삭제 표시 안 된 (.+) 수")
_BLOCK_RE = re.compile(r"삭제 표시 안 된 (.+)[이가] 있는 (.+)[은는] 삭제 표시할 수 없다\.?")


@dataclass(frozen=True)
class Referring:
    """이 자료를 가리키는 다른 자료의 행들. state 는 (열, 값) 이다."""

    model: str
    field: str
    state: tuple[str, str] | None


def _referring(phrase: str, entity: Entity, entities: Sequence[Entity]) -> Referring | None:
    """'미이수 수강 기록' 같은 말이 가리키는 자료. 둘 이상으로 읽히면 None."""
    found = []
    for other in entities:
        links = [c.name for c in other.columns if c.target == entity.table]
        states: dict[str, tuple[str, str] | None] = {other.label: None}
        for column in other.columns:
            for value, label in column.choices:
                states[f"{label} {other.label}"] = (column.name, value)
        if phrase in states:
            found += [Referring(other.model, link, states[phrase]) for link in links]
    return found[0] if len(found) == 1 else None


def _count(derived: Derived, entity: Entity, entities: Sequence[Entity]) -> Referring | None:
    match = _COUNT_RE.fullmatch(derived.text)
    return _referring(match[1], entity, entities) if match else None


def _block(rule: Rule, entity: Entity, entities: Sequence[Entity]) -> Referring | None:
    match = _BLOCK_RE.fullmatch(rule.text)
    if match is None or match[2] != entity.label or not rule.message or not entity.update_api:
        return None
    return _referring(match[1], entity, entities)


def check_name(entity: Entity, rule: Rule) -> str:
    """규칙 하나를 검사하는 함수의 이름."""
    return f"check_{entity.name}_{rule.br.lower().replace('-', '_')}"


def is_fixed_rule(rule: Rule, entity: Entity, entities: Sequence[Entity]) -> bool:
    """이 규칙은 찍을 수 있는가."""
    return _block(rule, entity, entities) is not None


def has_fixed_rows(entity: Entity, entities: Sequence[Entity]) -> bool:
    """찍을 수 있는 파생 값이 있는가. 목록 순서까지 정해야 하는 자료는 통째로 빈칸으로 둔다."""
    return entity.key is not None and len(unknown_values(entity, entities)) < len(entity.derived)


def unknown_values(entity: Entity, entities: Sequence[Entity]) -> list[Derived]:
    """찍을 수 없는 파생 값. 값마다 빈칸 하나가 된다."""
    return [d for d in entity.derived if _count(d, entity, entities) is None]


def _rows_code(entity: Entity, entities: Sequence[Entity]) -> str:
    lines = []
    for derived in entity.derived:
        rows = _count(derived, entity, entities)
        if rows is None:
            continue
        source = f"{rows.model}.objects.all()"
        if rows.state:
            source = f'{rows.model}.objects.filter({rows.state[0]}="{rows.state[1]}")'
        lines.append(f'        {derived.name}=count_of({source}, "{rows.field}"),')
    listed = "\n".join(lines)
    return f'''def {entity.name}_rows() -> QuerySet[{entity.model}]:
    """{entity.label} 전체에 찍을 수 있는 파생 값을 붙인다. 삭제 표시된 행도 남긴다."""
    return {entity.model}.objects.annotate(
{listed}
    )
'''


def _block_code(rule: Rule, entity: Entity, rows: Referring) -> str:
    name = entity.name
    state = f', {rows.state[0]}="{rows.state[1]}"' if rows.state else ""
    message = rule.message.replace("\\", "\\\\").replace('"', '\\"')
    head = f"def {check_name(entity, rule)}({name}: {entity.model}, changes: dict[str, Any])"
    return f'''{head} -> None:
    """{rule.br}: 가리키는 행이 있으면 삭제 표시를 막는다."""
    if not changes.get("is_deleted"):
        return
    if {rows.model}.objects.filter({rows.field}={name}, is_deleted=False{state}).exists():
        raise BusinessRuleViolation("{message}", br_id="{rule.br}")
'''


COUNT_OF = '''def count_of(rows: QuerySet[Any], reference: str) -> Coalesce:
    """바깥 행을 reference 로 가리키는, 삭제 표시 안 된 행의 수. 없으면 0."""
    pointing = rows.filter(**{reference: OuterRef("pk")}, is_deleted=False)
    counted = pointing.order_by().values(reference).annotate(n=Count("pk")).values("n")
    return Coalesce(Subquery(counted, output_field=IntegerField()), 0)
'''


def fixed_blocks(entities: Sequence[Entity]) -> list[str]:
    """fixed_rules.py 에 들어갈 함수들. 찍을 규칙이 없으면 빈 목록."""
    blocks = []
    for entity in entities:
        for rule in entity.rules:
            rows = _block(rule, entity, entities)
            if rows is not None:
                blocks.append(_block_code(rule, entity, rows))
        if has_fixed_rows(entity, entities):
            blocks.append(_rows_code(entity, entities))
    counted = any(has_fixed_rows(entity, entities) for entity in entities)
    return [COUNT_OF, *blocks] if counted else blocks
