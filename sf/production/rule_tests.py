"""규칙의 뜻을 몰라도 쓸 수 있는 시험을 찍는다. 사람이 합격 시험에서 빠뜨리기 쉬운 경우다 (T-35).

- 상태 규칙: 새로 등록하면 막히는 값은 수정(다른 자료로 옮기기, 되살리기)으로도 만들 수 없다.
- 행동 규칙(등록·바꾸기를 막는 규칙): 규칙에 나오지 않는 글만 고칠 때는 막지 않는다.
- 잠금 규칙(이미 있는 행을 고치거나 지우지 못하게 하는 규칙): 둘 다 맞지 않아 걸지 않는다.

셋은 규칙 문장의 낱말로 가른다. 행동 규칙은 수정에서 다르게 판정하는 것이 맞을 수 있어
앞의 시험을 걸지 않는다. 규칙이 옳은지는 여전히 사람이 쓴 합격 시험이 가린다.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from sf.production.blueprint import Column, Entity, Rule
from sf.production.fixed_rules import check_name, is_fixed_rule
from sf.production.scaffold import has_times

RULE_TESTS = "tests/test_stamped_rules.py"
_ACTION_RE = re.compile(r"등록|수정|바꾸|바꿀|바꾼|고르|고를|정하|정할|옮기|옮길|표시할|때")
_LOCK_RE = re.compile(r"(?:고치|수정하|지우)거나|(?:고칠|수정할|지울) 수 없")

_HEAD = '''"""규칙이 수정에서도 맞는지 본다. 합격 시험에서 빠뜨리기 쉬운 경우를 공장이 더한 것이다.

공장이 명세에서 찍은 코드다. 다시 찍으면 덮어쓰므로 사람이 쓰는 시험은 다른 파일에 둔다.
"""

import random
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from apps.{app} import rules
from apps.{app}.domain import BusinessRuleViolation
from apps.{app}.models import {models}

pytestmark = pytest.mark.django_db
Check = Callable[[Any, dict[str, Any]], None]
Values = dict[str, Any]
TRIALS = 200
COMMON = {{"id", "created_at", "updated_at", "updated_source", "row_version", "is_deleted"}}


class World:
    """지어낸 자료 한 벌. 같은 seed 는 늘 같은 자료를 만든다."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.made: dict[Any, list[Any]] = {{}}

    def _related(self, model: Any) -> Any:
        if model not in self.made:
            self.made[model] = []
            self.made[model] = [self.save(model, self.values(model)) for _ in range(2)]
        return self.rng.choice(self.made[model]) if self.made[model] else None

    def _value(self, field: Any) -> Any:
        if field.null and self.rng.random() < 0.25:
            return None
        if isinstance(field, models.ForeignKey):
            return self._related(field.related_model)
        if field.choices:
            return self.rng.choice([value for value, _ in field.choices])
        if isinstance(field, models.BooleanField):
            return self.rng.random() < 0.5
        if isinstance(field, models.DateField):
            return timezone.localdate() + timedelta(days=self.rng.randint(-2, 2))
        if isinstance(field, models.IntegerField):
            return self.rng.randint(1, 3)
        return str(self.rng.randrange(10**5)) if field.unique else self.rng.choice("가나")

    def values(self, model: Any, like: Values | None = None, keep: float = 0.0) -> Values:
        """열마다 값 하나. like 를 주면 keep 의 비율로 그 값을 그대로 쓴다."""
        made: Values = {{"is_deleted": self.rng.random() < 0.3}}
        for field in model._meta.concrete_fields:
            if field.name not in COMMON:
                same = like is not None and not field.unique and self.rng.random() < keep
                made[field.name] = like[field.name] if like and same else self._value(field)
        return made

    def save(self, model: Any, values: Values) -> Any:
        return model.objects.create(**values)


def refused(check: Check, row: Any, changes: Values) -> bool:
    try:
        check(row, changes)
    except BusinessRuleViolation:
        return True
    return False


def shown(values: Values) -> str:
    """실패를 읽을 수 있게, 가리키는 자료는 그 열까지 보인다."""

    def text(value: Any) -> str:
        if not isinstance(value, models.Model):
            return str(value)
        names = [f.attname for f in value._meta.concrete_fields if f.name not in COMMON]
        inside = ", ".join(f"{{name}}={{getattr(value, name)}}" for name in names)
        return f"{{type(value).__name__}}#{{str(value.pk)[:4]}}({{inside}})"

    return ", ".join(f"{{name}}={{text(value)}}" for name, value in values.items())


def like_a_new_row(world: World, model: Any, check: Check) -> str:
    """수정한 뒤의 값을 새로 등록할 때와 똑같이 판정하는가."""
    old = world.values(model)
    new = {{**world.values(model, old, 0.5), "is_deleted": False}}
    world.save(model, world.values(model, new, 0.8))
    if not old["is_deleted"] and refused(check, model(**old), old):
        return ""
    expected = refused(check, model(**new), new)
    row = world.save(model, old)
    changes = {{name: value for name, value in new.items() if value != old[name]}}
    if not changes or refused(check, row, changes) == expected:
        return ""
    verdict = "막히는 값인데 수정은 막지 않았다" if expected else "되는 값인데 수정은 막았다"
    return f"새로 등록하면 {{verdict}}\\n바꿀 값: {{shown(changes)}}\\n바꾸기 전: {{shown(old)}}"


def other_edit(world: World, model: Any, check: Check, column: str) -> str:
    """규칙과 상관없는 글만 고칠 때 막지 않는가. 화면과 엑셀은 바뀐 값만 넘긴다."""
    old = world.values(model)
    row = world.save(model, old)
    for link in model._meta.related_objects:
        for _ in range(2):
            child = {{**world.values(link.related_model), link.field.name: row}}
            world.save(link.related_model, child)
    if not refused(check, row, {{column: "고친 글"}}):
        return ""
    return f"{{column}} 만 고쳤는데 막았다\\n바꾸기 전: {{shown(old)}}"


def every_world(judge: Callable[[World], str]) -> None:
    for seed in range(TRIALS):
        problem = ""
        try:
            with transaction.atomic():
                problem = judge(World(seed))
                transaction.set_rollback(True)
        except IntegrityError:
            continue  # DB 가 받지 않는 자료는 있을 수 없는 자료다
        assert not problem, problem
'''

_STATE = '''

def test_{number}_{entity}_edits_are_judged_like_new_rows() -> None:
    """{br}: 새로 등록하면 막히는 값은 옮기기·되살리기 같은 수정으로도 만들 수 없다."""
    every_world(lambda world: like_a_new_row(world, {model}, rules.{check}))
'''

_ACTION = '''

def test_{number}_{entity}_other_edits_are_not_refused() -> None:
    """{br}: 규칙과 상관없는 글({column})만 고칠 때는 막지 않는다."""
    every_world(lambda world: other_edit(world, {model}, rules.{check}, "{column}"))
'''

_TODAY = "        if isinstance(field, models.DateField):\n"
_TIME = """        if isinstance(field, models.TimeField):
            return time(self.rng.randint(9, 11), self.rng.choice((0, 30)))
"""


def _head(app: str, models: str, entities: Sequence[Entity]) -> str:
    """시각 열이 없으면 앞서 찍은 시험과 글자까지 같다."""
    text = _HEAD.format(app=app, models=models)
    if not has_times(entities):
        return text
    text = text.replace("import timedelta\n", "import time, timedelta\n")
    return text.replace(_TODAY, _TIME + _TODAY)


def _free_text(entity: Entity, rule: Rule) -> Column | None:
    """규칙에 나오지 않는 글 열."""
    for column in entity.columns:
        plain = column.type in ("varchar", "text") and not (column.choices or column.unique)
        if plain and not column.target and column.label not in rule.text:
            return column
    return None


def _test(entity: Entity, rule: Rule) -> str:
    if _LOCK_RE.search(rule.text):
        return ""
    names = {
        "number": rule.br.replace("-", "").lower(),
        "br": rule.br,
        "entity": entity.name,
        "model": entity.model,
        "check": check_name(entity, rule),
    }
    if not _ACTION_RE.search(rule.text):
        return _STATE.format(**names)
    column = _free_text(entity, rule)
    return _ACTION.format(**names, column=column.name) if column else ""


def render_rule_tests(app: str, entities: Sequence[Entity]) -> str:
    """수정할 수 있는 자료의, 빈칸으로 둔 규칙마다 시험 하나. 걸 시험이 없으면 빈 글."""
    tests, used = [], []
    for entity in entities:
        if not entity.update_api:
            continue
        made = [_test(entity, r) for r in entity.rules if not is_fixed_rule(r, entity, entities)]
        if any(made):
            used.append(entity.model)
            tests += made
    if not tests:
        return ""
    return _head(app, ", ".join(sorted(used)), entities) + "".join(tests)
