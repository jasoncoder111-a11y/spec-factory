"""여러 행을 한 화면에 적는 화면. 시험 전용 자료 넷으로 덮는다. 값은 모두 지어낸 것이다."""

from collections.abc import Callable, Mapping
from typing import Any

from django.apps.registry import Apps
from django.db import connection, models
from django.db.models import QuerySet
from django.test import TestCase, override_settings
from rest_framework import serializers

from apps.core.domain import BusinessRuleViolation
from apps.core.models import BaseRecord
from apps.core.screens import Item, Screen
from apps.core.sheets import Sheet, SheetSet

FAKE_APPS = Apps()
GRADES = (("ok", "적합"), ("bad", "부적합"))


class FakeKind(BaseRecord):
    """시험 전용: 설비."""

    name = models.CharField(max_length=20)

    class Meta:
        apps = FAKE_APPS
        app_label = "core_fake_sheets"
        db_table = "test_core_fake_kind"


class FakeJob(BaseRecord):
    """시험 전용: 작업."""

    kind = models.ForeignKey(FakeKind, on_delete=models.PROTECT)
    name = models.CharField(max_length=20)

    class Meta:
        apps = FAKE_APPS
        app_label = "core_fake_sheets"
        db_table = "test_core_fake_job"


class FakePart(BaseRecord):
    """시험 전용: 항목."""

    kind = models.ForeignKey(FakeKind, on_delete=models.PROTECT)
    name = models.CharField(max_length=20)
    in_use = models.BooleanField(default=True)

    class Meta:
        apps = FAKE_APPS
        app_label = "core_fake_sheets"
        db_table = "test_core_fake_part"


class FakeMark(BaseRecord):
    """시험 전용: 결과."""

    job = models.ForeignKey(FakeJob, on_delete=models.PROTECT)
    part = models.ForeignKey(FakePart, on_delete=models.PROTECT)
    grade = models.CharField(max_length=5)
    memo = models.CharField(max_length=20, blank=True, default="")

    class Meta:
        apps = FAKE_APPS
        app_label = "core_fake_sheets"
        db_table = "test_core_fake_mark"


MODELS = (FakeKind, FakeJob, FakePart, FakeMark)


class NameInput(serializers.Serializer):
    row_version = serializers.IntegerField(required=False)
    name = serializers.CharField()


class MarkInput(serializers.Serializer):
    row_version = serializers.IntegerField(required=False)
    job = serializers.PrimaryKeyRelatedField(queryset=FakeJob._default_manager.all())
    part = serializers.PrimaryKeyRelatedField(queryset=FakePart._default_manager.all())
    grade = serializers.ChoiceField(choices=GRADES)
    memo = serializers.CharField(max_length=5, allow_blank=True, required=False)


class Query(serializers.Serializer):
    page = serializers.IntegerField(default=1)
    page_size = serializers.IntegerField(default=50)


def rows_of(model: type[BaseRecord], order: str) -> Callable[[Mapping[str, Any]], QuerySet[Any]]:
    return lambda _: model._default_manager.filter(is_deleted=False).order_by(order)


def _judge(grade: str, memo: str) -> None:
    if grade == "bad" and not memo:
        raise BusinessRuleViolation("BR-99", "까닭을 적어야 합니다.")


def create(**values: Any) -> BaseRecord:
    _judge(values["grade"], values.get("memo", ""))
    return FakeMark._default_manager.create(**values)


def update(row: Any, **changes: Any) -> BaseRecord:
    for name, value in changes.items():
        setattr(row, name, value)
    _judge(row.grade, row.memo)
    row.row_version += 1
    row.save()
    return FakeMark._default_manager.get(pk=row.pk)


def screen(path: str, model: type[BaseRecord], items: tuple[Item, ...], **more: Any) -> Screen:
    given: dict[str, Any] = {
        "title": ("name",),
        "derived": (),
        "filters": (),
        "rows": rows_of(model, "name"),
        "query": Query,
        "create_input": NameInput,
        "create": create,
        "label": path,
    }
    return Screen(path=path, model=model, items=items, **{**given, **more})


NAME, KIND = Item("name", "이름", "text"), Item("kind", "설비", "reference", target="kinds")
SCREENS = (
    screen("jobs", FakeJob, (KIND, NAME)),
    screen("kinds", FakeKind, (NAME,)),
    screen("parts", FakePart, (KIND, NAME, Item("in_use", "사용", "yes_no"))),
    screen(
        "marks",
        FakeMark,
        (
            Item("job", "작업", "reference", target="jobs"),
            Item("part", "항목", "reference", target="parts"),
            Item("grade", "판정", "choice", choices=GRADES),
            Item("memo", "메모", "text", optional=True),
        ),
        label="결과",
        title=("grade",),
        rows=rows_of(FakeMark, "created_at"),
        create_input=MarkInput,
        update_input=MarkInput,
        update=update,
    ),
)
SHEET = Sheet(path="marks", parent="job", item="part", shared=("kind", "kind"), only="in_use")
urlpatterns = SheetSet(SCREENS, (SHEET,)).urls()


@override_settings(ROOT_URLCONF=__name__)
class SheetTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with connection.schema_editor() as editor:
            for model in MODELS:
                editor.create_model(model)
        cls.addClassCleanup(cls._drop)
        super().setUpClass()

    @staticmethod
    def _drop() -> None:
        with connection.schema_editor() as editor:
            for model in reversed(MODELS):
                editor.delete_model(model)

    def setUp(self) -> None:
        self.kind = FakeKind._default_manager.create(name="펌프")
        self.job = FakeJob._default_manager.create(kind=self.kind, name="일1")
        self.first, self.second = self._part("가"), self._part("나")
        self.path = f"/jobs/{self.job.pk}/marks"

    def _part(self, name: str, **more: Any) -> FakePart:
        return FakePart._default_manager.create(**{"kind": self.kind, "name": name, **more})

    def _mark(self, part: FakePart, **more: Any) -> FakeMark:
        given = {"job": self.job, "part": part, "grade": "ok", **more}
        return FakeMark._default_manager.create(**given)

    def _send(self, *typed: tuple[FakePart, str, str]) -> Any:
        """화면을 열어 본 그대로에 typed 만 바꿔 보낸다."""
        data = {}
        for line in self.client.get(self.path).context["lines"]:
            data[line["seen_name"]] = line["seen"]
            for control in line["controls"]:
                data[control["item"].name] = control["value"]
        for part, grade, memo in typed:
            data |= {f"grade-{part.pk}": grade, f"memo-{part.pk}": memo}
        return self.client.post(self.path, data)

    def _saved(self) -> list[tuple[str, str, str, int]]:
        rows = FakeMark._default_manager.order_by("part__name")
        return [(r.part.name, r.grade, r.memo, r.row_version) for r in rows]

    def test_the_list_leads_to_the_sheet(self) -> None:
        self.assertContains(self.client.get("/jobs"), f'href="{self.path}"')
        self.assertContains(self.client.get("/jobs"), "결과 적기")
        self.assertNotContains(self.client.get("/kinds"), "결과 적기")

    def test_only_the_parts_of_this_job_are_listed(self) -> None:
        other = FakeKind._default_manager.create(name="팬")
        self._part("남의 것", kind=other)
        self._part("안 쓰는 것", in_use=False)
        self._mark(self._part("쓰던 것", in_use=False))
        self._part("지운 것", is_deleted=True)
        lines = self.client.get(self.path).context["lines"]
        self.assertEqual([x["cells"][0]["text"] for x in lines], ["가", "나", "쓰던 것"])

    def test_filled_lines_are_saved_together_and_blank_ones_skipped(self) -> None:
        self.assertRedirects(self._send((self.first, "ok", "")), "/jobs")
        self.assertEqual(self._saved(), [("가", "ok", "", 1)])
        self._send((self.first, "bad", "샘"), (self.second, "ok", ""))
        self.assertEqual(self._saved(), [("가", "bad", "샘", 2), ("나", "ok", "", 1)])

    def test_nothing_typed_changes_nothing(self) -> None:
        self._mark(self.first)
        page = self.client.get(self._send()["Location"])
        self.assertContains(page, "바뀐 값이 없습니다.")
        self.assertEqual(self._saved(), [("가", "ok", "", 1)])

    def test_one_refused_line_saves_none_and_keeps_the_typed_text(self) -> None:
        page = self._send((self.first, "ok", "적은 글"), (self.second, "bad", ""))
        self.assertContains(page, "까닭을 적어야 합니다. (BR-99)", status_code=422)
        self.assertContains(page, "아무것도 저장하지 않았습니다", status_code=422)
        self.assertContains(page, 'value="적은 글"', status_code=422)
        self.assertEqual(self._saved(), [])

    def test_every_wrong_line_is_told_at_once(self) -> None:
        page = self._send((self.first, "", "메모만"), (self.second, "ok", "너무 긴 메모입니다"))
        self.assertContains(page, "입력해 주세요.", status_code=422)
        self.assertEqual(sum(bool(x["error"]) for x in page.context["lines"]), 2)

    def test_a_line_changed_elsewhere_is_refused(self) -> None:
        data = {f"grade-{self.first.pk}": "ok", f"seen-{self.first.pk}": ""}
        self._mark(self.first, memo="먼저")
        page = self.client.post(self.path, data)
        self.assertContains(page, "다른 곳에서 이미 고쳤습니다", status_code=422)
        self.assertEqual(self._saved(), [("가", "ok", "먼저", 1)])

    def test_two_rows_for_one_part_are_left_to_the_list(self) -> None:
        self._mark(self.first)
        self._mark(self.first)
        self.assertContains(self.client.get(self.path), "둘 이상입니다")
        self._send((self.second, "ok", ""))
        self.assertEqual(len(self._saved()), 3)

    def test_a_missing_job_is_explained(self) -> None:
        FakeJob._default_manager.update(is_deleted=True)
        self.assertEqual(self.client.get(self.path).status_code, 404)

    def test_a_job_without_parts_says_so(self) -> None:
        FakePart._default_manager.update(is_deleted=True)
        self.assertContains(self.client.get(self.path), "펼칠 parts 자료가 없습니다.")
