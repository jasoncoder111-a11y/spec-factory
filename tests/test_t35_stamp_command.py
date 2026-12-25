"""T-35 업무 앱 찍기 (sf stamp) 서비스·어댑터·명령 테스트. 모델과 도구는 가짜, git 은 실제.

관련: T-35, F-06, F-08, BR-10, BR-11, NFR-03, 7-cli-spec §4 `sf stamp`.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

import sf.cli as cli
from sf.adapters.stamp_project import DjangoStampProject
from sf.adapters.store import SqliteSpecRepository, open_store
from sf.production.blueprint import UnsupportedSpec
from sf.production.ports import ChatMessage, ChatReply, CheckOutcome, ModelRequestRejected
from sf.production.slot_fill import CheckReport, NotReady, SlotResult
from sf.production.stamp import StampRefused, stamp_system
from sf.spec.services import ingest_package, unapproved_documents
from tests.t09_docs import valid_docs
from tests.test_t35_app_generator import MESSAGES, _erd, _spec
from tests.test_t35_slot_fill import GOOD, RULES, FakeModel, FakeWorkspace
from tests.test_t35_slot_workspace import FakeTools

Run = Callable[..., tuple[int, str, str]]
SLOT = "check_item_br_02"
ONE = RULES[: RULES.index("def item_rows")]


class Slots(FakeWorkspace):
    """빈칸이 하나인 앱. 본문이 GOOD 의 것이 아니면 BR-02 시험이 떨어진다."""

    def __init__(self, tested: bool = True, error: str = "") -> None:
        super().__init__(ONE)
        self.tested = tested
        self.error = error

    def check(self, text: str) -> CheckReport:
        if self.error:
            return CheckReport("mypy", self.error)
        # 임시 본문은 `return None` 앞에 빈칸 설명만 있다. 채운 본문에는 표시가 있다.
        done = "OK" in text or not self.tested
        return CheckReport("pytest", "", {} if done else {"test_br02_x": "E 틀림"})


class FakeProject:
    def __init__(self, slots: Slots | None = None, verdict: str = "pass") -> None:
        self.work = slots or Slots()
        self.verdict = verdict
        self.verified = 0

    def stamp(self) -> int:
        return 11

    def slots(self) -> Slots:
        return self.work

    def verify(self, out_dir: Path) -> tuple[CheckOutcome, ...]:
        self.verified += 1
        path = str(out_dir / "check-01.txt")
        return (CheckOutcome(1, "테스트", "pytest", "9", self.verdict, "3 passed", path),)


RIGHT = GOOD.replace("return None", 'return print("OK")')


def test_everything_filled_is_then_verified(tmp_path: Path) -> None:
    project, seen = FakeProject(), list[SlotResult]()
    outcome = stamp_system(project, FakeModel(RIGHT), tmp_path, seen.append)
    assert (outcome.files, outcome.left, outcome.stopped) == (11, (), None)
    assert [r.name for r in outcome.results] == [SLOT] == [r.name for r in seen]
    assert [c.verdict for c in outcome.checks] == ["pass"]


def test_a_slot_without_a_test_is_never_given_to_the_model(tmp_path: Path) -> None:
    model = FakeModel(RIGHT)
    outcome = stamp_system(FakeProject(Slots(tested=False)), model, tmp_path)
    assert (outcome.untested, outcome.left, model.asked) == ((SLOT,), (SLOT,), [])
    assert outcome.checks == ()


def test_unfilled_slots_stop_before_the_checks(tmp_path: Path) -> None:
    project = FakeProject()
    outcome = stamp_system(project, FakeModel(*[GOOD] * 4), tmp_path)
    assert (outcome.left, outcome.results[0].passed, project.verified) == ((SLOT,), False, 0)


def test_no_model_means_stamp_only(tmp_path: Path) -> None:
    outcome = stamp_system(FakeProject(), None, tmp_path)
    assert (outcome.left, outcome.results, outcome.stopped) == ((SLOT,), (), None)


def test_a_dead_model_keeps_what_was_done(tmp_path: Path) -> None:
    outcome = stamp_system(FakeProject(), FakeModel(), tmp_path)
    assert outcome.stopped == "끝" and outcome.left == (SLOT,)


def test_a_rejected_request_is_reported_as_stopped(tmp_path: Path) -> None:
    class Rejecting(FakeModel):
        def chat(self, messages: Sequence[ChatMessage], max_tokens: int) -> ChatReply:
            raise ModelRequestRejected("문맥 초과")

    assert stamp_system(FakeProject(), Rejecting(), tmp_path).stopped == "문맥 초과"


def test_broken_checks_before_filling_are_not_the_models_fault(tmp_path: Path) -> None:
    with pytest.raises(NotReady, match="타입"):
        stamp_system(FakeProject(Slots(error="타입")), FakeModel(RIGHT), tmp_path)


# --- 어댑터 -------------------------------------------------------------------


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   cwd=root, check=True, capture_output=True)  # fmt: skip


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "demo"
    docs, settings = project / "docs", project / "backend/config/settings"
    docs.mkdir(parents=True)
    settings.mkdir(parents=True)
    (docs / "6-erd.md").write_text(_erd())
    (docs / "7-swagger.json").write_text(_spec())
    (docs / "1-domain-definition.md").write_text(MESSAGES)
    (settings / "base.py").write_text('INSTALLED_APPS = [\n    "apps.core",\n]\n')
    url = 'urlpatterns = [\n    path("api/v1/core/", include("apps.core.api.urls")),\n]\n'
    (project / "backend/config/urls.py").write_text(url)
    (project / "backend/.importlinter").write_text("[importlinter]\n")
    bin_dir = project / "backend/.venv/bin"
    bin_dir.mkdir(parents=True)
    for tool in ("python", "ruff", "mypy", "pytest"):
        (bin_dir / tool).touch()
    (project / "backend/.gitignore").write_text(".venv/\n")
    (project / "sf.toml").write_text('[project]\nname = "demo"\n')
    _git(project, "init", "-q")
    _git(project, "add", ".")
    _git(project, "commit", "-qm", "처음")
    return project


def test_stamping_writes_the_app_and_its_migration(root: Path) -> None:
    tools = FakeTools()
    assert DjangoStampProject(root, "courses", tools).stamp() >= 10
    assert (root / "backend/apps/courses/crud.py").is_file()
    assert "python manage.py" in tools.called


def test_stamping_again_without_a_commit_is_fine_when_nothing_is_lost(root: Path) -> None:
    DjangoStampProject(root, "courses", FakeTools()).stamp()
    DjangoStampProject(root, "courses", FakeTools()).stamp()


@pytest.mark.parametrize("name", ["crud.py", "rules.py", "tests/test_stamped_rules.py"])
def test_uncommitted_edits_are_put_back_and_refused(root: Path, name: str) -> None:
    DjangoStampProject(root, "courses", FakeTools()).stamp()
    path = root / "backend/apps/courses" / name
    edited = path.read_text() + "\n\ndef by_hand() -> None:\n    return None\n"
    path.write_text(edited)
    with pytest.raises(StampRefused, match=Path(name).name):
        DjangoStampProject(root, "courses", FakeTools()).stamp()
    assert path.read_text() == edited


def test_an_app_the_factory_did_not_stamp_is_refused(root: Path) -> None:
    folder = root / "backend/apps/courses"
    folder.mkdir(parents=True)
    (folder / "models.py").write_text("# 사람이 쓴 모델\n")
    with pytest.raises(StampRefused, match="공장이 찍은 앱이 아닙니다"):
        DjangoStampProject(root, "courses", FakeTools()).stamp()
    assert (folder / "models.py").read_text() == "# 사람이 쓴 모델\n"


@pytest.mark.parametrize("app", ["core", "Safety", "a-b", "../x", "class", ""])
def test_unusable_app_names_are_refused(root: Path, app: str) -> None:
    with pytest.raises(StampRefused, match="앱 이름"):
        DjangoStampProject(root, app, FakeTools()).stamp()


def test_missing_documents_and_tools_are_refused(root: Path) -> None:
    (root / "backend/.venv/bin/mypy").unlink()
    with pytest.raises(StampRefused, match="mypy"):
        DjangoStampProject(root, "courses", FakeTools()).stamp()
    (root / "docs/6-erd.md").unlink()
    with pytest.raises(StampRefused, match=r"6-erd\.md"):
        DjangoStampProject(root, "courses", FakeTools()).stamp()


def test_a_failed_migration_is_reported(root: Path) -> None:
    with pytest.raises(StampRefused, match="기본값"):
        DjangoStampProject(root, "courses", FakeTools(python=(3, "기본값이 필요"))).stamp()


# --- 명령 ---------------------------------------------------------------------


@pytest.fixture
def run(
    root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Run:
    monkeypatch.setenv("SF_DB", str(tmp_path / "factory.sqlite3"))

    def call(project: object, model: object, *args: str) -> tuple[int, str, str]:
        monkeypatch.setattr(cli, "make_stamp_project", lambda p, app: project)
        monkeypatch.setattr(cli, "make_stamp_model", lambda config: model)
        code = cli.main(["stamp", "courses", "--project", str(root), *args])
        out = capsys.readouterr()
        return code, out.out, out.err

    return call


def test_command_reports_each_step_and_the_next_one(run: Run, root: Path) -> None:
    code, out, err = run(FakeProject(), FakeModel(RIGHT))
    assert code == 0 and out.startswith("sf stamp · demo · RUN-")
    assert "[통과] 코드 찍기 — 파일 11개" in out
    assert f"[통과] {SLOT} — 1번째 답" in out and "[통과] 1 테스트 — 3 passed" in out
    assert out.rstrip().splitlines()[-1].startswith("다음: ") and "sf gate backend" in out
    assert SLOT in err  # 오래 걸리므로 진행을 따로 보인다
    saved = next(root.glob(".sf/runs/*/stamp/slots.jsonl")).read_text()
    assert json.loads(saved)["name"] == SLOT


STALE = GOOD.replace("return None", 'return print("OK", item.name)')


class NamedSlots(Slots):
    def models(self) -> str:
        return "class Item:\n    name = models.CharField(max_length=9)\n"


def test_a_suspicious_answer_is_flagged_but_does_not_fail(run: Run, root: Path) -> None:
    code, out, _ = run(FakeProject(NamedSlots()), FakeModel(STALE))
    assert code == 0 and f"[주의] {SLOT} — 바꿀 값을 보지 않고 옛 값을 읽습니다" in out
    sheet = next(root.glob(".sf/runs/*/stamp/review.md"))
    assert str(sheet.relative_to(root)) in out.rstrip().splitlines()[-1]
    assert "`item.name`" in sheet.read_text(encoding="utf-8")


def test_an_earlier_answer_is_reviewed_again(run: Run, root: Path) -> None:
    """채운 뒤 다시 찍기만 해도 검토표가 나온다. 의심은 답이 바뀔 때까지 남는다."""
    project = FakeProject(NamedSlots())
    run(project, FakeModel(STALE))
    _, out, _ = run(project, FakeModel())
    assert f"[주의] {SLOT} — 바꿀 값을" in out


def test_no_sheet_while_nothing_is_filled(run: Run, root: Path) -> None:
    run(FakeProject(), FakeModel(), "--no-fill")
    assert not list(root.glob(".sf/runs/*/stamp/review.md"))


def test_unapproved_documents_are_called_out(run: Run) -> None:
    _, out, _ = run(FakeProject(), FakeModel(RIGHT))
    assert "[주의] 승인되지 않은 명세로 찍었습니다" in out and "6-erd.md" in out


@pytest.mark.parametrize(
    ("project", "model", "args", "expected"),
    [
        (FakeProject(), FakeModel(*[GOOD] * 4), (), (2, f"[대기] {SLOT}")),
        (FakeProject(Slots(tested=False)), FakeModel(), (), (2, "합격 시험이 없어")),
        (FakeProject(), FakeModel(), (), (3, "모델 서버")),
        (FakeProject(), FakeModel(), ("--no-fill",), (0, "[대기] 남은 빈칸 1개")),
        (FakeProject(verdict="fail"), FakeModel(RIGHT), (), (1, "[실패] 1 테스트")),
        (FakeProject(Slots(error="타입")), FakeModel(), (), (1, "빈칸을 채우기 전부터")),
    ],
)
def test_exit_codes(
    run: Run,
    project: FakeProject,
    model: FakeModel,
    args: tuple[str, ...],
    expected: tuple[int, str],
) -> None:
    result, out, _ = run(project, model, *args)
    assert (result, expected[1] in out) == (expected[0], True), out


@pytest.mark.parametrize(
    ("error", "code"), [(StampRefused("막힘", "할 일"), 3), (UnsupportedSpec("모르는 타입"), 1)]
)
def test_refusals_say_why(run: Run, error: Exception, code: int) -> None:
    class Refusing(FakeProject):
        def stamp(self) -> int:
            raise error

    result, out, _ = run(Refusing(), FakeModel())
    assert result == code and str(error) in out


def test_json_has_no_progress_and_carries_the_data(run: Run) -> None:
    _, out, err = run(FakeProject(), FakeModel(RIGHT), "--json")
    data = json.loads(out)["data"]
    assert err == "" and data["app"] == "courses" and data["left"] == []
    assert data["slots"] == [{"name": SLOT, "passed": True, "tries": 1}]
    schema = json.loads((Path(cli.__file__).parents[2] / "docs/7-cli-schema.json").read_text())
    assert set(data) <= set(schema["$defs"]["data_stamp"]["properties"])


def test_a_remote_model_address_is_refused(root: Path, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    """NFR-03: 추론은 localhost 로만 한다. 찍기 전에 거절한다."""
    monkeypatch.setenv("SF_DB", str(tmp_path / "factory.sqlite3"))
    monkeypatch.setenv("SF_STAMP_URL", "http://203.0.113.5:80")
    assert cli.main(["stamp", "courses", "--project", str(root)]) == 3
    assert "localhost" in capsys.readouterr().out
    assert not (root / "backend/apps/courses").exists()


def test_only_documents_approved_as_they_are_now_count(tmp_path: Path) -> None:
    repo = SqliteSpecRepository(open_store(tmp_path / "factory.sqlite3"))
    docs, names = valid_docs(), ("1-domain-definition.md", "6-erd.md")
    assert unapproved_documents(repo, "demo", docs, names) == list(names)
    ingest_package(repo, "demo", str(tmp_path), docs)
    package = repo.find_package_id("demo")
    assert package is not None
    document = repo.latest_document_id(package, "erd")
    assert document is not None
    repo.mark_approved(document)
    assert unapproved_documents(repo, "demo", docs, names) == ["1-domain-definition.md"]
    changed = {**docs, "6-erd.md": docs["6-erd.md"] + "\n한 줄 더\n"}
    assert unapproved_documents(repo, "demo", changed, names) == list(names)
