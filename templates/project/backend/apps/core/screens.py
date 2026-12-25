"""찍은 업무 앱의 화면: 자료마다 목록·등록·수정·삭제 표시.

업무 앱의 screens.py 는 화면 정의(Screen)만 적는다.
입력은 API 와 같은 입력 검사와 쓰기 함수를 거친다.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import time
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Model, Q, QuerySet
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import redirect, render
from django.urls import URLPattern, path, reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_http_methods
from rest_framework.serializers import Serializer

from apps.core.api.base import CONFLICT_MESSAGE, page_of
from apps.core.domain import BusinessRuleViolation
from apps.core.import_screens import ImportScreens
from apps.core.models import BaseRecord
from apps.core.system_screens import ABOUT, BACKUPS, SystemScreens

CHOICE_LIMIT = 100
YES_NO = (("true", "예"), ("false", "아니오"))
EMPTY = "-"
_CELLS = {
    "code": "code",
    "date": "date",
    "time": "date",
    "number": "num",
    "yes_no": "state",
    "choice": "state",
}


@dataclass(frozen=True)
class Item:
    """화면의 값 하나. kind: code·text·long·number·date·time·yes_no·choice·reference."""

    name: str
    label: str
    kind: str
    hint: str = ""
    optional: bool = False
    initial: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    target: str = ""  # reference 가 가리키는 화면의 path


@dataclass(frozen=True)
class Screen:
    """자료 하나의 화면. title 은 다른 화면에서 이 행을 가리킬 때 보이는 값들의 경로다."""

    path: str
    label: str
    model: type[BaseRecord]
    title: tuple[str, ...]
    items: tuple[Item, ...]
    derived: tuple[Item, ...]
    filters: tuple[Item, ...]
    rows: Callable[[Mapping[str, Any]], QuerySet[Any]]
    query: type[Serializer]
    create_input: type[Serializer]
    create: Callable[..., BaseRecord]
    update_input: type[Serializer] | None = None
    update: Callable[..., BaseRecord] | None = None
    exports: bool = False
    imports: bool = False


class _Refused(Exception):
    """저장하지 않고 폼을 다시 보인다."""

    def __init__(self, errors: Mapping[str, str], message: str = "", br_id: str = "") -> None:
        super().__init__(message)
        self.errors = errors
        self.message = message
        self.br_id = br_id


# --- 값 보이기 ---


def _shown(value: object) -> str:
    """시각은 초가 있을 때만 초까지 보인다. 브라우저의 시각 칸이 보내는 모양과 같다."""
    if isinstance(value, time) and not (value.second or value.microsecond):
        return value.strftime("%H:%M")
    return str(value)


def _piece(row: Model, route: str) -> str:
    """경로(facility__name)를 따라가 사람이 읽는 값을 얻는다."""
    *steps, last = route.split("__")
    found: Any = row
    for step in steps:
        found = getattr(found, step)
        if found is None:
            return ""
    shown = getattr(found, f"get_{last}_display", None)
    value = shown() if shown else getattr(found, last)
    return "" if value is None else _shown(value)


def title_of(row: Model, title: Sequence[str]) -> str:
    """행 하나를 가리키는 이름."""
    return " · ".join(piece for route in title if (piece := _piece(row, route))) or str(row.pk)


def _joins(title: Sequence[str], prefix: str = "") -> list[str]:
    """title 을 읽을 때 함께 가져올 외래 키."""
    return [prefix + route.rpartition("__")[0] for route in title if "__" in route]


def _raw(item: Item, row: Model) -> str:
    """입력 칸에 넣는 값. 보낸 값과 비교해 바뀐 칸을 찾는다."""
    value = getattr(row, f"{item.name}_id" if item.kind == "reference" else item.name)
    if value is None:
        return ""
    return str(value).lower() if item.kind == "yes_no" else _shown(value)


def _posted(data: QueryDict, name: str) -> str:
    return data.get(name, "").replace("\r\n", "\n").strip()


class ScreenSet:
    """화면들과 그 주소. 외래 키 칸은 가리키는 자료의 화면을 찾아 쓴다."""

    def __init__(self, screens: Sequence[Screen]) -> None:
        self._screens = {screen.path: screen for screen in screens}

    def urls(self) -> list[URLPattern]:
        """첫 화면은 첫 자료의 목록이다."""
        first = next(iter(self._screens))
        found = [path("", lambda _: redirect(f"{first}-list"), name="home")]
        for name, screen in self._screens.items():
            found += [
                path(name, self._list(screen), name=f"{name}-list"),
                path(f"{name}/new", self._new(screen), name=f"{name}-new"),
                path(f"{name}/choices", self._choices(screen), name=f"{name}-choices"),
            ]
            if screen.update:
                found.append(path(f"{name}/<uuid:pk>", self._edit(screen), name=f"{name}-edit"))
        imported = [s for s in self._screens.values() if s.imports]
        needs = {s.path: tuple(self._pointed(s)) for s in imported}
        found += ImportScreens(self._page, {s.path: s.label for s in imported}, needs).urls()
        return found + SystemScreens(self._page).urls()

    def _pointed(self, screen: Screen) -> list[str]:
        """이 자료가 가리키는 다른 자료의 이름."""
        targets = dict.fromkeys(i.target for i in screen.items if i.target not in ("", screen.path))
        return [self._screens[target].label for target in targets]

    # --- 그리기 ---

    def _render(
        self, request: HttpRequest, screen: Screen, name: str, status: int = 200, **more: Any
    ) -> HttpResponse:
        return self._page(request, name, screen.path, status, **more)

    def _page(
        self, request: HttpRequest, name: str, current: str, status: int = 200, **more: Any
    ) -> HttpResponse:
        """메뉴가 있는 틀에 그린다. current 는 자료 화면의 path 이거나 공통 화면의 주소 이름이다."""
        menu = [
            {"label": s.label, "url": reverse(f"{s.path}-list"), "current": s.path == current}
            for s in self._screens.values()
        ]
        system = [
            {"label": label, "url": reverse(url), "current": url == current}
            for label, url in (("백업", BACKUPS), ("정보", ABOUT))
        ]
        context: dict[str, Any] = {
            "app_name": settings.APP_NAME,
            "app_version": settings.APP_VERSION,
            "menu": menu,
            "system_menu": system,
        }
        screen = self._screens.get(current)
        if screen:
            # 템플릿은 함수를 만나면 부르므로 Screen 을 통째로 넘기지 않는다.
            context |= {
                "label": screen.label,
                "list_url": reverse(f"{screen.path}-list"),
            }
        return render(request, f"screens/{name}.html", {**context, **more}, status=status)

    def _links(self, screen: Screen, row: Model) -> list[dict[str, str]]:
        """목록의 줄마다 수정 앞에 놓는 단추. 기본은 없다."""
        return []

    def _missing(self, request: HttpRequest, screen: Screen) -> HttpResponse:
        return self._render(request, screen, "missing", 404)

    def _cell(self, item: Item, row: Model) -> dict[str, str]:
        kind = _CELLS.get(item.kind, "")
        if item.kind == "reference":
            target = getattr(row, item.name)
            shown = title_of(target, self._screens[item.target].title) if target else ""
        elif item.kind in ("yes_no", "choice"):
            value = _raw(item, row)
            shown = dict(item.choices or YES_NO).get(value, value)
        else:
            shown = _raw(item, row)
        return {"text": shown or EMPTY, "kind": kind}

    def _options(self, screen: Screen, text: str, kept: str) -> tuple[list[dict[str, Any]], bool]:
        """고를 수 있는 행 최대 CHOICE_LIMIT 개와 더 있는지. 고른 행(kept)은 늘 남긴다."""
        joins = _joins(screen.title)
        rows = screen.rows({})
        if joins:
            rows = rows.select_related(*joins)
        for word in text.split():
            match = Q()
            for route in screen.title:
                match |= Q(**{f"{route}__icontains": word})
            rows = rows.filter(match)
        found = list(rows[: CHOICE_LIMIT + 1])
        more = len(found) > CHOICE_LIMIT
        found = found[:CHOICE_LIMIT]
        key = _uuid(kept)
        if key and all(row.pk != key for row in found):
            found = [*screen.model._default_manager.filter(pk=key), *found]
        options = [
            {
                "value": str(row.pk),
                "label": title_of(row, screen.title),
                "selected": row.pk == key,
            }
            for row in found
        ]
        return options, more

    def _control(self, item: Item, value: str, error: str = "") -> dict[str, Any]:
        """입력 칸 하나를 그리는 데 필요한 값."""
        control: dict[str, Any] = {"item": item, "value": value, "error": error}
        if item.kind == "reference":
            options, control["more"] = self._options(self._screens[item.target], "", value)
            control["search_url"] = reverse(f"{item.target}-choices")
        else:
            labels = YES_NO if item.kind == "yes_no" else item.choices
            options = [{"value": v, "label": t, "selected": v == value} for v, t in labels]
        return {**control, "options": options}

    # --- 목록 ---

    def _list(self, screen: Screen) -> Callable[..., HttpResponse]:
        shown = [item for item in (*screen.items, *screen.derived) if item.kind != "long"]
        joins = [i.name for i in shown if i.kind == "reference"]
        for item in screen.items:
            if item.kind == "reference":
                joins += _joins(self._screens[item.target].title, f"{item.name}__")

        def view(request: HttpRequest) -> HttpResponse:
            names = [item.name for item in screen.filters]
            given = {n: v for n in names if (v := _posted(request.GET, n))}
            query = screen.query(data={**given, "page": request.GET.get("page") or 1})
            valid = query.is_valid()
            errors = {} if valid else {n: _first(e) for n, e in query.errors.items()}
            page: dict[str, Any] = {"count": 0, "results": []}
            if valid:
                rows = screen.rows(query.validated_data)
                page = page_of(rows.select_related(*joins) if joins else rows, query.validated_data)
            filters = [
                self._control(item, given.get(item.name, ""), errors.get(item.name, ""))
                for item in screen.filters
            ]
            table = [
                {
                    "url": reverse(f"{screen.path}-edit", args=[row.pk]) if screen.update else "",
                    "links": self._links(screen, row),
                    "title": title_of(row, screen.title),
                    "cells": [self._cell(item, row) for item in shown],
                }
                for row in page["results"]
            ]
            return self._render(
                request,
                screen,
                "list",
                200 if valid else 400,
                filters=filters,
                filtered=bool(given),
                heads=[{"label": i.label, "kind": _CELLS.get(i.kind, "")} for i in shown],
                rows=table,
                acts=screen.update is not None or any(row["links"] for row in table),
                count=page["count"],
                invalid=not valid,
                import_url=reverse(f"{screen.path}-import") if screen.imports else "",
                export_url=_export_url(screen, given) if valid else "",
                **_paging(given, page["count"], query.validated_data if valid else {}),
            )

        return require_GET(view)

    def _choices(self, screen: Screen) -> Callable[..., HttpResponse]:
        def view(request: HttpRequest) -> HttpResponse:
            options, more = self._options(
                screen, _posted(request.GET, "find"), _posted(request.GET, "kept")
            )
            return render(request, "screens/_options.html", {"options": options, "more": more})

        return require_GET(view)

    # --- 등록·수정 ---

    def _form(
        self, request: HttpRequest, screen: Screen, row: BaseRecord | None, refused: _Refused | None
    ) -> HttpResponse:
        """처음 여는 폼과, 저장하지 못해 적은 값을 그대로 다시 보이는 폼."""
        errors = refused.errors if refused else {}
        values = {
            item.name: _posted(request.POST, item.name)
            if refused
            else (_raw(item, row) if row else item.initial)
            for item in _inputs(screen, row)
        }
        version = str(row.row_version) if row else ""
        return self._render(
            request,
            screen,
            "form",
            422 if refused else 200,
            row=row,
            title=title_of(row, screen.title) if row else "",
            row_version=_posted(request.POST, "row_version") if refused else version,
            controls=[
                self._control(item, values[item.name], errors.get(item.name, ""))
                for item in _inputs(screen, row)
            ],
            refused=refused,
        )

    def _new(self, screen: Screen) -> Callable[..., HttpResponse]:
        def view(request: HttpRequest) -> HttpResponse:
            if request.method != "POST":
                return self._form(request, screen, None, None)
            try:
                items = _inputs(screen, None)
                given = {item.name: _posted(request.POST, item.name) for item in items}
                screen.create(**_checked(screen.create_input, items, given))
            except (_Refused, BusinessRuleViolation) as error:
                return self._form(request, screen, None, _refusal(error))
            messages.success(request, f"{screen.label}: 등록했습니다.")
            return redirect(f"{screen.path}-list")

        return require_http_methods(["GET", "POST"])(view)

    def _edit(self, screen: Screen) -> Callable[..., HttpResponse]:
        def view(request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
            row = screen.rows({}).filter(pk=pk).first()
            if row is None:
                return self._missing(request, screen)
            if request.method != "POST":
                return self._form(request, screen, row, None)
            try:
                done = _save(screen, row, request.POST)
            except (_Refused, BusinessRuleViolation) as error:
                # 쓰기 함수가 넣어 둔 값이 남지 않게 새로 읽는다.
                row = screen.rows({}).get(pk=pk)
                return self._form(request, screen, row, _refusal(error))
            messages.success(request, f"{screen.label}: {done}")
            return redirect(f"{screen.path}-list")

        return require_http_methods(["GET", "POST"])(view)


# --- 입력 ---


def _uuid(text: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


def _first(errors: Any) -> str:
    return " ".join(str(error) for error in errors)


def _refusal(error: _Refused | BusinessRuleViolation) -> _Refused:
    if isinstance(error, _Refused):
        return error
    return _Refused({}, error.message, error.br_id)


def _inputs(screen: Screen, row: BaseRecord | None) -> list[Item]:
    """등록·수정 입력에 있는 칸만 보인다."""
    source = screen.update_input if row else screen.create_input
    names = source().fields if source else {}
    return [item for item in screen.items if item.name in names]


def _checked(
    source: type[Serializer], items: Sequence[Item], given: Mapping[str, str]
) -> dict[str, Any]:
    """빈 필수 칸을 먼저 보고 나머지는 API 와 같은 입력 검사로 본다."""
    blank = {i.name: "입력해 주세요." for i in items if not i.optional and not given.get(i.name)}
    text = {item.name for item in items if item.kind in ("code", "text", "long")}
    data = {n: v if v or n in text else None for n, v in given.items() if n not in blank}
    form = source(data={**data, "row_version": 0}, partial=True)
    valid = form.is_valid()
    errors = {} if valid else {name: _first(found) for name, found in form.errors.items()}
    if errors or blank:
        raise _Refused({**errors, **blank}, "입력한 값을 확인해 주세요.")
    return {name: form.validated_data[name] for name in data}


def _save(screen: Screen, row: BaseRecord, data: QueryDict) -> str:
    """바뀐 칸만 고치거나 삭제 표시한다. 한 일을 돌려준다."""
    assert screen.update is not None and screen.update_input is not None
    if _posted(data, "row_version") != str(row.row_version):
        raise _Refused({}, CONFLICT_MESSAGE)
    if _posted(data, "action") == "delete":
        with transaction.atomic():
            screen.update(row, is_deleted=True, updated_source="manual")
        return "삭제했습니다."
    items = [i for i in _inputs(screen, row) if _posted(data, i.name) != _raw(i, row)]
    if not items:
        return "바뀐 값이 없습니다."
    changes = _checked(screen.update_input, items, {i.name: _posted(data, i.name) for i in items})
    with transaction.atomic():
        screen.update(row, **changes, updated_source="manual")
    return "저장했습니다."


def _export_url(screen: Screen, given: Mapping[str, str]) -> str:
    """지금 조회 조건 그대로 내보내는 주소. 양식이 없으면 빈 글자."""
    if not screen.exports:
        return ""
    return f"/api/v1/{screen.path}/export.xlsx" + (f"?{urlencode(given)}" if given else "")


def _paging(given: Mapping[str, str], count: int, used: Mapping[str, Any]) -> dict[str, Any]:
    """지금 쪽, 전체 쪽 수, 앞뒤 쪽 주소."""
    page, size = used.get("page", 1), used.get("page_size", 1)
    pages = max(1, -(-count // size))
    link = {n: f"?{urlencode({**given, 'page': n})}" for n in (page - 1, page + 1)}
    return {
        "page": page,
        "pages": pages,
        "previous": link[page - 1] if 1 < page <= pages + 1 else "",
        "next": link[page + 1] if page < pages else "",
    }
