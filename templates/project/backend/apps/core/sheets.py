"""여러 행을 한 화면에 적는다. 작업 하나를 열어 점검 항목마다 결과를 한 줄씩 적는 것처럼 쓴다.

한 줄이라도 막히면 아무것도 저장하지 않고, 막힌 줄마다 까닭을 보인다.
줄마다 업무 앱의 입력 검사와 쓰기 함수를 거치므로 규칙은 다른 화면과 같다.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from django.contrib import messages
from django.db import transaction
from django.db.models import Model, Q
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import redirect
from django.urls import URLPattern, path, reverse
from django.views.decorators.http import require_http_methods

from apps.core.api.base import CONFLICT_MESSAGE
from apps.core.domain import BusinessRuleViolation
from apps.core.models import BaseRecord
from apps.core.screens import (
    _CELLS,
    Item,
    Screen,
    ScreenSet,
    _checked,
    _inputs,
    _posted,
    _raw,
    _refusal,
    _Refused,
    title_of,
)

TWICE = "이 줄의 자료가 둘 이상입니다. 목록에서 고치세요."


@dataclass(frozen=True)
class Sheet:
    """parent 하나에서 item 을 모두 펼쳐 path 자료를 한 줄씩 적는다.

    shared 는 parent 와 item 이 함께 가리키는 자료의 열 이름이다. 같은 것을 가리키는 item 만 펼친다.
    only 가 있으면 그 열이 예인 item 만 펼치되, 이미 적은 줄은 남긴다.
    """

    path: str
    parent: str
    item: str
    shared: tuple[str, str]
    only: str = ""


@dataclass(frozen=True)
class _Line:
    """펼친 줄 하나. rows 는 이미 적은 행이고 보통 없거나 하나다."""

    target: Model
    rows: tuple[BaseRecord, ...]

    @property
    def row(self) -> BaseRecord | None:
        return self.rows[0] if self.rows else None

    @property
    def seen(self) -> str:
        """화면을 연 뒤 다른 곳에서 고쳤는지 알아보는 표."""
        return f"{self.row.pk}:{self.row.row_version}" if self.row else ""

    def name(self, field: str) -> str:
        return f"{field}-{self.target.pk}"


class SheetSet(ScreenSet):
    """자료 화면에 '한 번에 적기' 화면을 더한다. 목록의 줄마다 들어가는 단추가 생긴다."""

    def __init__(self, screens: Sequence[Screen], sheets: Sequence[Sheet]) -> None:
        super().__init__(screens)
        self._sheets = tuple(sheets)

    def urls(self) -> list[URLPattern]:
        return super().urls() + [
            path(
                f"{self._parent(sheet).path}/<uuid:pk>/{sheet.path}",
                self._sheet(sheet),
                name=self._url_name(sheet),
            )
            for sheet in self._sheets
        ]

    def _links(self, screen: Screen, row: Model) -> list[dict[str, str]]:
        return [
            {
                "url": reverse(self._url_name(sheet), args=[row.pk]),
                "label": f"{self._screens[sheet.path].label} 적기",
            }
            for sheet in self._sheets
            if self._parent(sheet).path == screen.path
        ]

    def _url_name(self, sheet: Sheet) -> str:
        return f"{self._parent(sheet).path}-{sheet.path}"

    def _pointed_by(self, sheet: Sheet, field: str) -> Screen:
        items = self._screens[sheet.path].items
        return self._screens[next(i.target for i in items if i.name == field)]

    def _parent(self, sheet: Sheet) -> Screen:
        return self._pointed_by(sheet, sheet.parent)

    def _lines(self, sheet: Sheet, parent: Model) -> list[_Line]:
        written: dict[Any, list[BaseRecord]] = {}
        for row in self._screens[sheet.path].rows({}).filter(**{sheet.parent: parent}):
            written.setdefault(getattr(row, f"{sheet.item}_id"), []).append(row)
        ours, theirs = sheet.shared
        wanted = Q(**{theirs: getattr(parent, f"{ours}_id")})
        if sheet.only:
            wanted &= Q(**{sheet.only: True}) | Q(pk__in=list(written))
        targets = self._pointed_by(sheet, sheet.item).rows({}).filter(wanted)
        return [_Line(target, tuple(written.get(target.pk, ()))) for target in targets]

    def _typed(self, sheet: Sheet, row: BaseRecord | None) -> list[Item]:
        """줄마다 적는 칸. parent 와 item 은 줄이 정한다."""
        fixed = (sheet.parent, sheet.item)
        return [i for i in _inputs(self._screens[sheet.path], row) if i.name not in fixed]

    def _drawn(
        self,
        request: HttpRequest,
        sheet: Sheet,
        parent: Model,
        errors: Mapping[Any, _Refused] | None = None,
    ) -> HttpResponse:
        """errors 가 있으면 적은 값을 그대로 다시 보인다."""
        owner, child = self._parent(sheet), self._screens[sheet.path]
        about = self._pointed_by(sheet, sheet.item)
        hidden = (sheet.shared[1], sheet.only)
        told = [i for i in about.items if i.name not in hidden and i.kind != "long"]
        lines = []
        for line in self._lines(sheet, parent):
            refused = errors.get(line.target.pk) if errors else None
            controls = []
            for item in self._typed(sheet, line.row) if len(line.rows) < 2 else ():
                value = _raw(item, line.row) if line.row else item.initial
                if errors is not None:
                    value = _posted(request.POST, line.name(item.name))
                wrong = refused.errors.get(item.name, "") if refused else ""
                named = replace(item, name=line.name(item.name))
                controls.append(self._control(named, value, wrong))
            seen_name = line.name("seen")
            lines.append(
                {
                    "cells": [self._cell(item, line.target) for item in told],
                    "controls": controls,
                    "note": TWICE if len(line.rows) > 1 else "",
                    "error": refused,
                    "seen_name": seen_name,
                    "seen": line.seen if errors is None else _posted(request.POST, seen_name),
                }
            )
        typed = self._typed(sheet, None)
        return self._render(
            request,
            owner,
            "sheet",
            422 if errors else 200,
            heading=f"{child.label} 적기",
            title=title_of(parent, owner.title),
            item_label=about.label,
            heads=[{"label": i.label, "kind": _CELLS.get(i.kind, "")} for i in told],
            typed=typed,
            width=len(told) + len(typed),
            lines=lines,
            refused=bool(errors),
        )

    def _write(self, sheet: Sheet, parent: Model, line: _Line, data: QueryDict) -> bool:
        """줄 하나를 등록하거나 바뀐 칸만 고친다. 한 일이 없으면 거짓."""
        child = self._screens[sheet.path]
        items = self._typed(sheet, line.row)
        given = {item.name: _posted(data, line.name(item.name)) for item in items}
        if _posted(data, line.name("seen")) != line.seen:
            raise _Refused({}, CONFLICT_MESSAGE)
        if line.row is None:
            if all(given[item.name] == item.initial for item in items):
                return False
            given |= {sheet.parent: str(parent.pk), sheet.item: str(line.target.pk)}
            child.create(**_checked(child.create_input, _inputs(child, None), given))
            return True
        assert child.update is not None and child.update_input is not None
        changed = [item for item in items if given[item.name] != _raw(item, line.row)]
        if changed:
            values = {item.name: given[item.name] for item in changed}
            checked = _checked(child.update_input, changed, values)
            child.update(line.row, **checked, updated_source="manual")
        return bool(changed)

    def _write_all(
        self, sheet: Sheet, parent: Model, data: QueryDict
    ) -> tuple[int, dict[Any, _Refused]]:
        """모두 저장하거나 하나도 저장하지 않는다. 막힌 줄은 모두 찾아 돌려준다."""
        count, errors = 0, dict[Any, _Refused]()
        with transaction.atomic():
            for line in self._lines(sheet, parent):
                if len(line.rows) > 1:
                    continue
                try:
                    with transaction.atomic():
                        count += self._write(sheet, parent, line, data)
                except (_Refused, BusinessRuleViolation) as error:
                    errors[line.target.pk] = _refusal(error)
            if errors:
                transaction.set_rollback(True)
        return count, errors

    def _sheet(self, sheet: Sheet) -> Callable[..., HttpResponse]:
        owner = self._parent(sheet)

        def view(request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
            parent = owner.rows({}).filter(pk=pk).first()
            if parent is None:
                return self._missing(request, owner)
            if request.method != "POST":
                return self._drawn(request, sheet, parent)
            count, errors = self._write_all(sheet, parent, request.POST)
            if errors:
                return self._drawn(request, sheet, parent, errors)
            done = f"{count}줄 저장했습니다." if count else "바뀐 값이 없습니다."
            messages.success(request, f"{self._screens[sheet.path].label}: {done}")
            return redirect(f"{owner.path}-list")

        return require_http_methods(["GET", "POST"])(view)
