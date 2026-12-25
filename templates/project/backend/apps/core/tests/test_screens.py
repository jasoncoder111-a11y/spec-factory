"""공통 화면의 목록·등록·수정·삭제 표시. 업무 앱이 없어도 시험 전용 모델로 덮는다.

이 파일은 ROOT_URLCONF 로도 쓴다. 값은 모두 지어낸 것이다.
"""

from collections.abc import Mapping
from datetime import time
from typing import Any

from django.apps.registry import Apps
from django.db import connection, models
from django.db.models import QuerySet
from django.test import TestCase, override_settings
from rest_framework import serializers

from apps.core.domain import BusinessRuleViolation
from apps.core.models import BaseRecord
from apps.core.screens import CHOICE_LIMIT, Item, Screen, ScreenSet

FAKE_APPS = Apps()


class FakeBox(BaseRecord):
    """시험 전용: 상자. 다른 상자 안에 들어갈 수 있다."""

    code = models.CharField(max_length=20)
    size = models.PositiveIntegerField(default=1)
    is_open = models.BooleanField(default=True)
    kept_on = models.DateField(null=True)
    opens_at = models.TimeField(null=True)
    outer = models.ForeignKey("self", null=True, on_delete=models.PROTECT)

    class Meta:
        apps = FAKE_APPS
        app_label = "core_fake_screens"
        db_table = "test_core_fake_box"


class BoxInput(serializers.Serializer):
    row_version = serializers.IntegerField(required=False)
    code = serializers.CharField(max_length=5)
    size = serializers.IntegerField(max_value=9)
    is_open = serializers.BooleanField()
    kept_on = serializers.DateField(allow_null=True)
    opens_at = serializers.TimeField(input_formats=["%H:%M", "%H:%M:%S"], allow_null=True)
    outer = serializers.PrimaryKeyRelatedField(
        queryset=FakeBox._default_manager.all(), allow_null=True
    )


class BoxQuery(serializers.Serializer):
    code = serializers.CharField(required=False)
    page = serializers.IntegerField(min_value=1, default=1)
    page_size = serializers.IntegerField(default=2)


def rows(filters: Mapping[str, Any]) -> QuerySet[Any]:
    found = FakeBox._default_manager.filter(is_deleted=False).order_by("code")
    return found.filter(code=filters["code"]) if "code" in filters else found


def create(**values: Any) -> BaseRecord:
    if values["code"] == "금지":
        raise BusinessRuleViolation("BR-99", "쓸 수 없는 이름입니다.")
    return FakeBox._default_manager.create(**values)


def update(row: BaseRecord, **changes: Any) -> BaseRecord:
    for name, value in changes.items():
        setattr(row, name, value)
    row.row_version += 1
    row.save()
    return row


BOX = Screen(
    path="boxes",
    label="상자",
    model=FakeBox,
    title=("code", "outer__code"),
    items=(
        Item("code", "이름", "code"),
        Item("size", "크기", "number", initial="1"),
        Item("is_open", "열림", "yes_no", initial="true"),
        Item("kept_on", "보관일", "date", optional=True),
        Item("opens_at", "여는 시각", "time", optional=True),
        Item("outer", "바깥 상자", "reference", optional=True, target="boxes"),
    ),
    derived=(),
    filters=(Item("code", "이름", "text"),),
    rows=rows,
    query=BoxQuery,
    create_input=BoxInput,
    create=create,
    update_input=BoxInput,
    update=update,
    exports=True,
)
urlpatterns = ScreenSet([BOX]).urls()


@override_settings(ROOT_URLCONF=__name__)
class ScreenTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with connection.constraint_checks_disabled(), connection.schema_editor() as editor:
            editor.create_model(FakeBox)
        cls.addClassCleanup(cls._drop)
        super().setUpClass()

    @staticmethod
    def _drop() -> None:
        with connection.constraint_checks_disabled(), connection.schema_editor() as editor:
            editor.delete_model(FakeBox)

    def _send(self, path: str, **data: str) -> Any:
        given = {"code": "가", "size": "1", "is_open": "true", "kept_on": "", "outer": ""}
        given["opens_at"] = ""
        return self.client.post(path, {**given, **data})

    def _add(self, code: str, **values: Any) -> FakeBox:
        return FakeBox._default_manager.create(code=code, **values)

    def test_register_then_list(self) -> None:
        self.assertRedirects(self.client.get("/"), "/boxes")
        self.assertContains(self.client.get("/boxes"), "등록한 상자 자료가 없습니다.")
        self.assertContains(self.client.get("/boxes/new"), "고르세요")
        outer = self._add("큰 상자")
        self.assertEqual(self._send("/boxes/new", outer=str(outer.pk))["Location"], "/boxes")
        page = self.client.get("/boxes")
        self.assertContains(page, "상자: 등록했습니다.")
        self.assertContains(page, "<td>큰 상자</td>", html=True)
        self.assertContains(page, "/api/v1/boxes/export.xlsx")

    def test_wrong_values_and_rules_keep_the_typed_text(self) -> None:
        page = self._send("/boxes/new", code="", size="10")
        self.assertContains(page, "입력해 주세요.", status_code=422)
        self.assertContains(page, 'value="10"', status_code=422)
        self.assertContains(self._send("/boxes/new", code="금지"), "BR-99", status_code=422)
        self.assertFalse(FakeBox._default_manager.exists())

    def test_edit_delete_and_stale_forms(self) -> None:
        path = f"/boxes/{self._add('가').pk}"
        self.assertContains(self.client.get(path), "상자 수정")
        self._send(path, row_version="1")
        self.assertEqual(FakeBox._default_manager.get().row_version, 1)
        self.assertRedirects(self._send(path, row_version="1", size="3"), "/boxes")
        self.assertEqual(FakeBox._default_manager.get().size, 3)
        stale = self._send(path, row_version="1", size="4")
        self.assertContains(stale, "다른 곳에서 이미 고쳤습니다", status_code=422)
        self.assertRedirects(self._send(path, row_version="2", action="delete"), "/boxes")
        self.assertContains(self.client.get(path), "이미 삭제했습니다", status_code=404)

    def test_a_time_is_shown_as_the_browser_sends_it(self) -> None:
        path = f"/boxes/{self._add('가', opens_at=time(9, 30)).pk}"
        self.assertContains(self.client.get("/boxes"), '<td class="date">09:30</td>', html=True)
        self.assertContains(self.client.get(path), 'value="09:30" type="time" step="any"')
        self._send(path, row_version="1", opens_at="09:30")
        self.assertEqual(FakeBox._default_manager.get().row_version, 1)
        self._send(path, row_version="1", opens_at="10:05")
        self.assertEqual(FakeBox._default_manager.get().opens_at, time(10, 5))
        wrong = self._send(path, row_version="2", opens_at="24:00")
        self.assertEqual(wrong.status_code, 422)

    def test_filters_and_pages(self) -> None:
        for code in ("가", "나", "다"):
            self._add(code)
        self.assertContains(self.client.get("/boxes"), "?page=2")
        self.assertContains(self.client.get("/boxes?page=2"), "이전 쪽")
        self.assertContains(self.client.get("/boxes", {"code": "나"}), "전체 1건")
        self.assertContains(
            self.client.get("/boxes?page=x"), "조회 조건을 확인해 주세요.", status_code=400
        )

    def test_choices_are_limited_and_never_picked_automatically(self) -> None:
        boxes = [FakeBox(code=f"상자{n:03}") for n in range(CHOICE_LIMIT + 5)]
        FakeBox._default_manager.bulk_create(boxes)
        self.assertContains(self.client.get("/boxes/new"), "바깥 상자 찾기")
        found = self.client.get("/boxes/choices", {"find": "상자104"})
        self.assertContains(found, "상자104")
        self.assertNotContains(found, "selected")
        kept = self.client.get("/boxes/choices", {"find": "상자001", "kept": str(boxes[-1].pk)})
        self.assertContains(kept, f'value="{boxes[-1].pk}" selected')
