"""찍은 앱의 채점 도구 연결. 도구는 가짜 실행기로 바꾼다."""

import subprocess
from pathlib import Path
from typing import NoReturn

import pytest

from sf.adapters.process import ProcessLimitExceeded
from sf.adapters.slot_workspace import DjangoSlotWorkspace, ToolFailed, stamp_app
from sf.production.slot_text import empty_slots, fill
from tests.test_t35_app_generator import MESSAGES, _erd, _spec

FAILED = """
=== FAILURES ===
___________________ test_br02_x[1-True] ___________________
apps/a/tests/test_a.py:3: in test_br02_x
    assert 1 == 2
E   assert 1 == 2
___________________ ERROR at setup of test_other ___________________
E   KeyError: 'x'
=== short test summary info ===
FAILED apps/a/tests/test_a.py::test_br02_x
"""


class FakeTools:
    """도구 이름별 (종료 코드, 출력). 부른 명령을 모은다."""

    def __init__(self, **answers: tuple[int, str]) -> None:
        self.answers = answers
        self.called: list[str] = []
        self.hang = False

    def __call__(
        self, args: list[str], cwd: Path, timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        tool = Path(args[0]).name
        self.called.append(" ".join([tool, *args[1:2]]))
        if tool == "pytest" and self.hang:
            raise subprocess.TimeoutExpired(args, timeout or 0.0)
        code, output = self.answers.get(tool, (0, ""))
        return subprocess.CompletedProcess(args, code, output, "")


@pytest.fixture
def backend(tmp_path: Path) -> Path:
    folder = tmp_path / "backend/apps/a"
    (folder / "tests").mkdir(parents=True)
    (folder / "rules.py").write_text("원래 = 1\n")
    (folder / "tests/test_a.py").write_text("def test_br02_x():\n    assert 1 == 2\n")
    return tmp_path / "backend"


def _work(backend: Path, tools: FakeTools) -> DjangoSlotWorkspace:
    return DjangoSlotWorkspace(backend, "a", Path("/bin"), tools)


def test_failures_are_read_by_test_name_and_the_file_is_restored(backend: Path) -> None:
    work = _work(backend, FakeTools(pytest=(1, FAILED)))
    report = work.check("임시 = 2\n")
    assert set(report.failures) == {"test_br02_x", "test_other"}
    assert "assert 1 == 2" in report.failures["test_br02_x"]
    assert work.rules() == "원래 = 1\n"


def test_type_error_stops_before_the_tests(backend: Path) -> None:
    tools = FakeTools(mypy=(1, "error: 타입"))
    report = _work(backend, tools).check("임시 = 2\n")
    assert (report.stage, report.error) == ("mypy", "error: 타입")
    assert not any(call.startswith("pytest") for call in tools.called)


def test_endless_code_counts_as_a_failed_try(backend: Path) -> None:
    tools = FakeTools()
    tools.hang = True
    work = _work(backend, tools)
    assert work.check("임시 = 2\n").stage == "시간 초과"
    assert work.rules() == "원래 = 1\n"


def test_code_that_spawns_too_much_counts_as_a_failed_try(backend: Path) -> None:
    def spawn(args: list[str], cwd: Path, timeout: float | None) -> NoReturn:
        raise ProcessLimitExceeded(64)

    work = DjangoSlotWorkspace(backend, "a", Path("/bin"), spawn)
    assert "64" in work.check("임시 = 2\n").error
    assert work.rules() == "원래 = 1\n"


def test_broken_tests_are_not_blamed_on_the_model(backend: Path) -> None:
    work = _work(backend, FakeTools(pytest=(4, "수집 실패")))
    with pytest.raises(ToolFailed, match="수집 실패"):
        work.check("임시 = 2\n")
    assert work.rules() == "원래 = 1\n"


def test_test_source_is_found(backend: Path) -> None:
    work = _work(backend, FakeTools())
    assert work.test_source("test_br02_x").startswith("def test_br02_x")
    assert work.test_source("test_none") == ""


def test_stamping_twice_keeps_the_filled_slots(tmp_path: Path) -> None:
    docs, settings = tmp_path / "docs", tmp_path / "backend/config/settings"
    docs.mkdir()
    settings.mkdir(parents=True)
    (docs / "6-erd.md").write_text(_erd())
    (docs / "7-swagger.json").write_text(_spec())
    (docs / "1-domain-definition.md").write_text(MESSAGES)
    (settings / "base.py").write_text('INSTALLED_APPS = [\n    "apps.core",\n]\n')
    url = 'urlpatterns = [\n    path("api/v1/core/", include("apps.core.api.urls")),\n]\n'
    (tmp_path / "backend/config/urls.py").write_text(url)
    (tmp_path / "backend/.importlinter").write_text("[importlinter]\n")
    stamp_app(tmp_path, "courses", Path("/bin"), FakeTools())
    rules = tmp_path / "backend/apps/courses/rules.py"
    name = "check_course_br_03"
    assert name in empty_slots(rules.read_text())
    rules.write_text(fill(rules.read_text(), name, "    return None"))
    stamp_app(tmp_path, "courses", Path("/bin"), FakeTools())
    assert name not in empty_slots(rules.read_text())
    assert (tmp_path / "backend/apps/courses/migrations/__init__.py").is_file()


def test_unused_imports_are_removed_only_when_every_slot_is_filled(backend: Path) -> None:
    tools = FakeTools()
    work = _work(backend, tools)
    work.save('def a() -> None:\n    """x"""\n    raise NotImplementedError("a")\n')
    assert tools.called == ["ruff format"]
    work.save('def a() -> None:\n    """x"""\n    return None\n')
    assert tools.called[1:] == ["ruff check", "ruff format"]
