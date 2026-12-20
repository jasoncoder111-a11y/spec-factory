"""T-22 화면 이슈 실행 규칙: 넘기는 문서, 테스트 거르기, 프로세스 제한, 사람 시간.

관련: T-22, F-06, AC-06.1, AC-06.2, AC-06.6, BR-09, BR-10, BR-21, BR-23, 8-plan §8.1.
값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from functools import partial
from pathlib import Path

import pytest

from sf import cli
from sf.adapters.agent import OpenCodeAgent
from sf.adapters.git import GitWorkspace
from sf.adapters.model_server import OpenAICompatibleServer
from sf.adapters.process import ProcessLimitExceeded, run_in
from sf.adapters.store import SqliteIssueRepository, open_store
from sf.adapters.tools import IssueGateTools
from sf.cli.run import SpecExcerpt
from sf.gate.drafts import draft_findings
from sf.production.domain import parse_plan_tasks
from sf.production.services import PLAN_MAX_TOKENS, plan_issues, run_issue
from sf.spec.domain import screen_excerpt
from tests.test_t13_issues import PKG, seed
from tests.test_t14_run import World, _clock, _close_connections, _request, _world, project

__all__ = ["_close_connections", "project"]  # 픽스처를 이 모듈에서도 쓴다

# ---------------------------------------------------------------- 화면 이슈에 넘기는 문서

WIREFRAME = """# 화면

## 1. 화면 목록 WF-xx

| **WF-01** | 비품 목록 |
| **WF-02** | 비품 상세 |

## 2. 화면별 설명

### 2.1 WF-01 비품 목록

#### 구성 요소

```text
### 코드 안의 제목은 제목이 아니다
[대여] 버튼
```

#### 오류 상태

저장하지 못했습니다.

### 2.2 WF-02 비품 상세

상세 본문

## 3. 화면 이동 흐름

WF-01 에서 WF-02 로
"""


def test_screen_excerpt_takes_whole_section_of_each_screen() -> None:
    """표의 한 줄이 아니라 그 화면의 구성·오류 문구까지, 다음 화면 앞에서 끊는다."""
    text = screen_excerpt({"4-wireframes.md": WIREFRAME}, ["WF-01", "FR-02"])
    assert text.startswith("### 2.1 WF-01 비품 목록")
    assert "[대여] 버튼" in text and text.endswith("저장하지 못했습니다.")
    assert "상세 본문" not in text and "이동 흐름" not in text


def test_screen_excerpt_last_section_and_unknown_key() -> None:
    docs = {"4-wireframes.md": WIREFRAME}
    assert screen_excerpt(docs, ["WF-02"]).endswith("상세 본문")
    assert screen_excerpt(docs, ["WF-0", "WF-09"]) == ""


def test_screen_context_is_wireframe_and_guide_only() -> None:
    docs = {"4-wireframes.md": WIREFRAME, "2-PRD.md": "| **FR-02** | 비품 관리 본문 |"}
    text = SpecExcerpt(docs, "# 통합 가이드").screen(["WF-01", "FR-02"])
    assert "WF-01 비품 목록" in text and text.endswith("# 통합 가이드")
    assert "비품 관리 본문" not in text
    assert "없음" in SpecExcerpt(docs).screen(["FR-02"])


def test_only_fe_issues_get_the_screen_context(tmp_path: Path) -> None:
    """AC-06.2: fe 이슈의 테스트·구현 프롬프트에는 화면용 문서만 들어간다."""
    world = _world(tmp_path, gate=[True], backend_approved=True)
    run_issue(world.ports(), _request(tmp_path, number=13), _clock)
    assert world.context.asked == []
    assert [role for role, _ in world.agent.calls] == ["test", "implement"]
    assert all("와이어프레임 절과 통합 가이드" in prompt for _, prompt in world.agent.calls)


# ---------------------------------------------------------------- 테스트 거르기

SPEC = {
    "paths": {
        "/api/v1/equipment": {"get": {"parameters": [{"name": "q", "in": "query"}]}},
        "/api/v1/equipment/{id}": {"patch": {}},
        "/api/v1/{resource}/export.xlsx": {"get": {}},
    },
    "components": {
        "schemas": {"Equipment": {"properties": {"asset_no": {}, "name": {}, "results": {}}}}
    },
}


def _drafts(body: str) -> tuple[str, ...]:
    return draft_findings({"tests/test_a.py": body}, SPEC)


@pytest.mark.parametrize(
    "line",
    [
        'r = c.get("/api/v1/equipment?q=맥")',
        'r = c.get(f"/api/v1/equipment/{eq.id}")',
        'r = c.get("/api/v1/equipment/" + str(eq.id))',
        'r = c.get("/api/v1/equipment/{}".format(eq.id))',
        'r = c.get(f"/api/v1/{path}")',
        'r = c.get(f"/api/v1/{resource}/export.xlsx{query}")',
        'r = c.get(f"{BASE}/equipment")',
        "r = c.get(unknown)",
        'r = c.patch(f"{BASE}/equipment/{eq.id}", {"name": "가"})',
        'r = c.get("/equipment/new/")',
    ],
)
def test_documented_calls_are_kept(line: str) -> None:
    assert _drafts(f'BASE = "/api/v1"\n\ndef test_a():\n    {line}\n    assert r\n') == ()


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ('r = c.get("/api/v1/equipments")', "명세에 없는 주소 /api/v1/equipments"),
        ('r = c.get("/api/v1/equipment/")', "명세에 없는 주소 /api/v1/equipment/"),
        ('r = c.get(f"{BASE}/equipment/{x}/nope")', "주소 /api/v1/equipment/{…}/nope"),
        ('r = c.get(f"/api/v1/equipment/{x}/history")', "/api/v1/equipment/{…}/history"),
        ('r = c.patch("/api/v1/equipment", {"title": 1})', "명세에 없는 필드 title"),
        ('r = c.get("/api/v1/equipment").json()["items"]', "명세에 없는 필드 items"),
    ],
)
def test_undocumented_address_or_field_is_found(line: str, problem: str) -> None:
    (found,) = _drafts(f'BASE = "/api/v1"\n\ndef test_a():\n    {line}\n    assert r\n')
    assert found.startswith("tests/test_a.py:4 ") and found.endswith(problem)


def test_response_field_through_a_variable_is_checked() -> None:
    body = (
        'def test_a():\n    body = c.get("/api/v1/equipment").json()\n'
        '    assert body["results"][0]["naem"] == "가"\n'
    )
    assert _drafts(body) == ("tests/test_a.py:3 명세에 없는 필드 naem",)


@pytest.mark.parametrize(
    "body",
    [
        "assert False, '아직 구현 안 됨'",
        "pytest.fail('구현 필요')",
        "self.fail()",
        "raise NotImplementedError",
        "self.assertTrue(False)",
        "pass",
        '"""설명만 있다."""',
    ],
)
def test_placeholder_tests_are_found(body: str) -> None:
    (found,) = _drafts(f"def test_a():\n    {body}\n")
    assert "자리표시 테스트 test_a" in found


def test_conditional_failure_and_helpers_are_kept() -> None:
    body = (
        "def helper():\n    raise NotImplementedError\n\n"
        "def test_a():\n    if not rows:\n        pytest.fail('행이 없다')\n    assert rows\n"
    )
    assert _drafts(body) == ()


def test_broken_python_is_found_and_empty_spec_checks_form_only() -> None:
    assert "구문 오류" in _drafts("def test_a(:\n")[0]
    body = 'def test_a():\n    assert c.get("/api/v9/x").json()["y"]\n'
    assert draft_findings({"t.py": body}, {}) == ()


def test_rejected_draft_is_not_committed_and_goes_back_to_the_agent(tmp_path: Path) -> None:
    """두 종류를 일부러 넣은 시험 이슈: 구현 전에 걸러지고, 까닭을 받아 테스트부터 다시 쓴다."""
    bad = (
        'def test_url():\n    assert c.get("/api/v1/nope")\n\ndef test_later():\n    assert False\n'
    )
    good = 'def test_url():\n    assert c.get("/api/v1/equipment")\n'
    world = _world(tmp_path, gate=[True])
    world.workspace.drafts = [{"tests/test_a.py": bad}, {"tests/test_a.py": good}]
    world.test_filter = lambda files: draft_findings(files, SPEC)
    outcome = run_issue(world.ports(), _request(tmp_path, number=11), _clock)
    assert outcome.verdict == "pass"
    assert [(a.role, a.outcome) for a in outcome.attempts] == [
        ("test", "fail"), ("test", "pass"), ("implement", "pass")
    ]  # fmt: skip
    rejected = outcome.attempts[0].rejected_tests
    assert len(rejected) == 2 and "/api/v1/nope" in rejected[0] and "test_later" in rejected[1]
    assert [e for e in world.workspace.events if "테스트 작성" in e] == ["commit #11 테스트 작성"]
    first, second, implement = (prompt for _, prompt in world.agent.calls)
    assert "걸러졌다" not in first and "걸러졌다" not in implement
    assert all(line in second for line in rejected)
    assert outcome.retries == 1


def test_cli_shows_rejected_tests(project: World, capsys: pytest.CaptureFixture[str]) -> None:
    project.workspace.drafts = [{"tests/test_a.py": "def test_a():\n    pass\n"}]
    project.test_filter = lambda files: draft_findings(files, SPEC)
    assert cli.main(["run", "11"]) == 0
    assert "거른 테스트: tests/test_a.py:1 아무것도" in capsys.readouterr().out


def test_workspace_lists_uncommitted_tests_only(tmp_path: Path) -> None:
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "sf@example.invalid"],
                 ["config", "user.name", "sf"]):  # fmt: skip
        run_in(["git", *args], tmp_path)
    tests = tmp_path / "backend" / "tests"
    tests.mkdir(parents=True)
    for name in ("test_old.py", "test_edit.py", "test_gone.py"):
        (tests / name).write_text("a = 1\n", encoding="utf-8")
    ws = GitWorkspace(tmp_path)
    ws.commit_all("init")
    (tests / "test_edit.py").write_text("a = 2\n", encoding="utf-8")
    (tests / "test_gone.py").unlink()
    (tests / "test_새것.py").write_text("a = 3\n", encoding="utf-8")
    (tests / "test_staged.py").write_text("a = 4\n", encoding="utf-8")
    run_in(["git", "add", "backend/tests/test_staged.py"], tmp_path)
    (tmp_path / "views.py").write_text("b = 1\n", encoding="utf-8")
    assert ws.pending_tests() == {
        "backend/tests/test_edit.py": "a = 2\n",
        "backend/tests/test_새것.py": "a = 3\n",
        "backend/tests/test_staged.py": "a = 4\n",
    }


# ---------------------------------------------------------------- 커밋하지 않은 파일 (PR #33 검토)


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _repository(root: Path, files: dict[str, str]) -> GitWorkspace:
    """files 를 main 에 커밋한 저장소."""
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "sf@example.invalid")
    _git(root, "config", "user.name", "sf")
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return GitWorkspace(root)


def test_run_stops_when_other_branch_has_uncommitted_files(
    project: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """사용자가 고치던 파일이나 다른 이슈의 잔여물이 있으면 시작하지 않고 파일을 보인다."""
    project.workspace.elsewhere = ("docs/메모.md",)
    assert cli.main(["run", "11"]) == 3
    assert "docs/메모.md" in capsys.readouterr().out
    assert project.workspace.events == [] and project.agent.calls == []
    assert project.rows("SELECT COUNT(*) FROM attempt") == [(0,)]
    assert project.rows("SELECT state FROM issue WHERE github_number = 11") == [("waiting",)]


def test_uncommitted_files_count_only_on_another_branch(tmp_path: Path) -> None:
    """이슈 브랜치에 남은 파일은 끊긴 실행이라 이어서 한다. 확인만으로 인덱스를 바꾸지 않는다."""
    ws = _repository(tmp_path, {"a.md": "1"})
    assert ws.uncommitted_elsewhere("feature-11") == ()
    (tmp_path / "a.md").write_text("2", encoding="utf-8")
    _git(tmp_path, "add", "a.md")
    (tmp_path / ".sf").mkdir()
    (tmp_path / ".sf/log").write_text("x", encoding="utf-8")
    assert ws.uncommitted_elsewhere("feature-11") == ("a.md",)
    assert _git(tmp_path, "diff", "--cached", "--name-only").split() == ["a.md"]
    ws.start_branch("feature-11")
    assert ws.uncommitted_elsewhere("feature-11") == ()


def test_files_set_aside_are_always_shown(
    project: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """통과한 실행이라도 치운 파일과 stash 이름을 [주의]로 보인다."""
    project.workspace.strays = [("backend/apps/x/views.py",)]
    assert cli.main(["run", "11"]) == 0
    out = capsys.readouterr().out
    assert "[주의]" in out and "backend/apps/x/views.py" in out
    assert "git stash" in out and "시도 1" in out


def test_rejected_drafts_do_not_reach_the_next_issue(
    project: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """사람 필요로 끝나면 거른 초안도 치워, 다음 이슈 브랜치로 따라가지 않게 한다."""
    project.workspace.drafts = [{"tests/test_a.py": "def test_a():\n    pass\n"}] * 3
    project.workspace.leftovers = ("tests/test_a.py",)
    project.test_filter = lambda files: draft_findings(files, SPEC)
    assert cli.main(["run", "11"]) == 2
    assert [e for e in project.workspace.events if e.startswith("aside")]
    out = capsys.readouterr().out
    assert "[주의]" in out and "tests/test_a.py" in out


def test_set_aside_all_cleans_the_folder(tmp_path: Path) -> None:
    ws = _repository(tmp_path, {"app/views.py": "1"})
    (tmp_path / "app/tests").mkdir()
    (tmp_path / "app/tests/test_a.py").write_text("t", encoding="utf-8")
    (tmp_path / "app/views.py").write_text("2", encoding="utf-8")
    assert ws.set_aside_all("남은 파일") == ("app/tests/test_a.py", "app/views.py")
    assert _git(tmp_path, "status", "--porcelain") == ""
    assert "남은 파일" in _git(tmp_path, "stash", "list")


@pytest.mark.parametrize(
    "command",
    [("rm", "-q", "app/views.py"), ("mv", "app/views.py", "app/v2.py"), ("add", "-N", "app/n.py")],
)
def test_set_aside_survives_a_touched_index(tmp_path: Path, command: tuple[str, ...]) -> None:
    """에이전트가 git rm·mv·add -N 을 해도 멈추지 않고, 구현 삭제가 테스트 커밋에 들지 않는다."""
    ws = _repository(tmp_path, {"app/views.py": "길이가 있는 본문\n" * 5})
    (tmp_path / "app/n.py").write_text("새 파일", encoding="utf-8")
    (tmp_path / "app/tests").mkdir()
    (tmp_path / "app/tests/test_a.py").write_text("t", encoding="utf-8")
    _git(tmp_path, *command)
    assert ws.set_aside_code("시도 1")
    assert ws.commit_all("테스트 작성")
    changed = _git(tmp_path, "show", "--format=", "--name-status", "--no-renames", "HEAD")
    assert changed.split() == ["A", "app/tests/test_a.py"]


def test_workspace_in_a_subfolder_uses_its_own_paths(tmp_path: Path) -> None:
    """프로젝트가 저장소의 하위 폴더에 있어도 고친 파일을 찾고 치운다."""
    _repository(tmp_path, {"pkg/app/views.py": "1", "pkg/app/tests/test_a.py": "1"})
    for name in ("views.py", "tests/test_a.py"):
        (tmp_path / "pkg/app" / name).write_text("2", encoding="utf-8")
    ws = GitWorkspace(tmp_path / "pkg")
    assert ws.set_aside_code("시도 1") == ("app/views.py",)
    assert ws.pending_tests() == {"app/tests/test_a.py": "2"}


def test_interrupted_plan_keeps_dependencies(tmp_path: Path) -> None:
    """GitHub 이슈를 만들다 멈춰도 선행 작업은 이미 기록돼 있다."""

    class Interrupted:
        def create_issue(self, *args: object) -> int:
            raise KeyboardInterrupt

    conn = open_store(tmp_path / "factory.db")
    seed(conn)
    meta = "  관련: FR-01 · 의존: {} · 영역: be · 복잡도: 하\n"
    plan = "- [ ] T-01 가\n" + meta.format("없음") + "- [ ] T-02 나\n" + meta.format("T-01")
    repo = SqliteIssueRepository(conn)
    plan_issues(repo, None, PKG, plan)
    with pytest.raises(KeyboardInterrupt):
        plan_issues(repo, Interrupted(), PKG, plan + "- [ ] T-03 다\n" + meta.format("T-02"))  # type: ignore[arg-type]
    count = conn.execute("SELECT COUNT(*) FROM issue_dependency").fetchone()[0]
    conn.close()
    assert count == 2


# ---------------------------------------------------------------- 프로세스 제한

# 자기 자신을 다시 부르는 테스트 (T-08 사례). 제한이 고장 나도 컴퓨터를 채우지 않게 깊이를 막는다.
SELF_CALLING = """
import os, subprocess, sys

def test_self():
    depth = int(os.environ.get("SF_DEPTH", "0"))
    assert depth < 12
    env = {**os.environ, "SF_DEPTH": str(depth + 1)}
    subprocess.run([sys.executable, "-m", "pytest", "-q", __file__], env=env, check=True)
"""
limited = partial(run_in, max_processes=4)


def _alive(marker: str) -> str:
    listed = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True, check=True)
    return "\n".join(line for line in listed.stdout.splitlines() if marker in line)


def test_self_calling_test_is_stopped_with_all_descendants(tmp_path: Path) -> None:
    (tmp_path / "test_self.py").write_text(SELF_CALLING, encoding="utf-8")
    command = [sys.executable, "-m", "pytest", "-q", "test_self.py"]
    with pytest.raises(ProcessLimitExceeded, match="4개"):
        limited(command, tmp_path, 60)
    assert _alive(str(tmp_path)) == ""


def test_gate_fails_on_self_calling_test(tmp_path: Path) -> None:
    (tmp_path / "test_self.py").write_text(SELF_CALLING, encoding="utf-8")
    tools = IssueGateTools(tmp_path, runner=limited)
    run = tools._t.module("pytest", "-q", "test_self.py")
    assert run.code is None and "상한 4개를 넘어" in run.text


def test_agent_reports_process_limit(tmp_path: Path) -> None:
    def too_many(args: list[str], cwd: Path, timeout: float | None) -> object:
        raise ProcessLimitExceeded(64)

    agent = OpenCodeAgent(tmp_path, "m", "http://127.0.0.1:8081", too_many, lambda u: True)  # type: ignore[arg-type]
    result = agent.run("test", "p", tmp_path / "r.md")
    assert (result.ok, result.summary) == (False, "하위 프로세스 개수 초과")
    assert "64개" in (tmp_path / "r.md").read_text(encoding="utf-8")


def test_timeout_stops_descendants_even_in_their_own_session(tmp_path: Path) -> None:
    """시간 제한은 새 세션을 연 손자까지 멈춘다. 전에는 바로 아래 자식만 멈췄다."""
    marker = f"sf-t22-{os.getpid()}"
    child = f"import time; time.sleep(30)  # {marker}"
    parent = (
        "import subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', {child!r}], start_new_session=True); "
        "time.sleep(30)"
    )
    began = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_in([sys.executable, "-c", parent], tmp_path, 2.5)
    assert time.monotonic() - began < 15
    assert _alive(marker) == ""


def test_large_output_and_environment_pass_through(tmp_path: Path) -> None:
    code = (
        "import os, sys; print('가' * 300000); print(os.environ['X'], file=sys.stderr); sys.exit(3)"
    )
    done = run_in([sys.executable, "-c", code], tmp_path, 30, {**os.environ, "X": "값"})
    assert (done.returncode, len(done.stdout), done.stderr) == (3, 300001, "값\n")


# ---------------------------------------------------------------- 사람이 고친 시간


def test_human_minutes_are_recorded_and_shown_per_issue(
    project: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """이슈별 표에 에이전트 시간과 사람 시간이 함께 나온다."""
    conn = project.conn
    assert cli.main(["run", "11", "--human", "--minutes", "45"]) == 0
    conn.execute(  # T-22 전에 시간 없이 남긴 사람 시도
        "INSERT INTO attempt (id, created_at, issue_id, seq, role, author, outcome, started_at,"
        " ended_at) VALUES ('old', 'x', 'i2', 1, 'implement', 'human', 'pass',"
        " '2027-01-12T09:00:00+00:00', '2027-01-12T09:03:00+00:00')"
    )
    conn.commit()
    capsys.readouterr()
    assert cli.main(["status", "--time"]) == 0
    lines = capsys.readouterr().out.splitlines()
    (row,) = (line.split() for line in lines if line.startswith("T-01"))
    assert row[-2:] == ["1", "45분"]
    (old,) = (line for line in lines if line.startswith("T-02"))
    assert old.endswith("기록 없음 1회")
    assert cli.main(["status", "--time", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]["times"]
    assert data[0]["agent_attempts"] == 0 and 2700 <= data[0]["human_seconds"] < 2760


@pytest.mark.parametrize("args", [["--human"], ["--minutes", "5"]])
def test_human_and_minutes_go_together(
    project: World, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """시간을 빠뜨리면 나중에 알 수 없으므로 시작하지 않는다."""
    assert cli.main(["run", "11", *args]) == 3
    assert "--minutes" in capsys.readouterr().out
    assert project.rows("SELECT COUNT(*) FROM attempt") == [(0,)]


# ---------------------------------------------------------------- 나눈 계획


def test_work_line_reaches_every_prompt(tmp_path: Path) -> None:
    """`작업:` 줄에 적은 파일과 주소가 테스트·구현 프롬프트에 들어간다."""
    (task,) = parse_plan_tasks(
        "- [ ] T-01 모델\n  관련: FR-01 · 의존: 없음 · 영역: db · 복잡도: 하\n"
        "  작업: 파일 두 개만 고친다\n  - [ ] 조건\n"
    )
    assert (task.work, task.conditions) == ("파일 두 개만 고친다", ("조건",))
    world = _world(tmp_path, gate=[True])
    run_issue(world.ports(), _request(tmp_path, number=11, tasks={"T-01": task}), _clock)
    assert len(world.agent.calls) == 2
    assert all("작업: 파일 두 개만 고친다" in prompt for _, prompt in world.agent.calls)


def test_changed_plan_updates_waiting_issues_only(tmp_path: Path) -> None:
    """나눈 계획을 다시 옮기면 시작 전 이슈의 제목·선행 작업이 바뀌고, 끝난 이슈는 그대로다."""
    conn = open_store(tmp_path / "factory.db")
    seed(conn)
    meta = "  관련: FR-01 · 의존: {} · 영역: fe · 복잡도: 하\n"
    old = "- [x] T-01 가\n" + meta.format("없음") + "- [ ] T-02 나\n" + meta.format("T-01")
    new = (
        "- [x] T-01 바뀐 가\n" + meta.format("없음")
        + "- [ ] T-02 좁힌 나\n" + meta.format("T-03")
        + "- [ ] T-03 다\n" + meta.format("T-01")
    )  # fmt: skip
    repo = SqliteIssueRepository(conn)
    plan_issues(repo, None, PKG, old)
    plan_issues(repo, None, PKG, new, dry_run=True)
    assert [i.title for i in repo.issues("pkg-1")] == ["가", "나"]
    plan_issues(repo, None, PKG, new)
    assert [i.title for i in repo.issues("pkg-1")] == ["가", "좁힌 나", "다"]
    links = conn.execute(
        "SELECT i.task_key, d.task_key FROM issue_dependency x JOIN issue i ON i.id = x.issue_id "
        "JOIN issue d ON d.id = x.depends_on_id ORDER BY 1"
    ).fetchall()
    conn.close()
    assert [tuple(row) for row in links] == [("T-02", "T-03"), ("T-03", "T-01")]


def test_reply_timeout_covers_the_largest_answer() -> None:
    """허용한 토큰을 느린 속도(초당 5토큰)로 다 써도 시간 제한에 걸리지 않는다."""
    waited: list[float] = []

    def transport(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        waited.append(timeout)
        return 200, b'{"choices": [{"message": {"content": "ok"}}]}'

    OpenAICompatibleServer("llama.cpp", "m", transport=transport).chat([], PLAN_MAX_TOKENS)
    assert waited[0] >= PLAN_MAX_TOKENS / 5


def test_test_stage_without_tests_retries_with_the_reason(tmp_path: Path) -> None:
    """테스트 단계에서 구현만 쓰면 커밋하지 않고, 까닭을 다음 프롬프트에 넣는다."""
    world = _world(tmp_path, gate=[True])
    world.workspace.drafts = [{}, {"backend/apps/x/tests/test_x.py": "def test_x(): assert f()"}]
    world.workspace.strays = [("backend/apps/x/views.py",)]
    outcome = run_issue(world.ports(), _request(tmp_path, number=11), _clock)
    assert [a.outcome for a in outcome.attempts][:2] == ["fail", "pass"]
    assert "구현 파일만 고쳤다: backend/apps/x/views.py" in outcome.attempts[0].rejected_tests[0]
    assert "테스트 파일(test_*.py)을 하나도 쓰지 않았다" in world.agent.calls[1][1]


def test_set_aside_code_keeps_tests_and_can_be_restored(tmp_path: Path) -> None:
    """구현 파일만 stash 로 옮긴다. 테스트와 .sf/ 는 그대로이고 구현은 되살릴 수 있다."""

    def git(*args: str) -> str:
        done = subprocess.run(["git", "-C", str(tmp_path), *args], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return done.stdout

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    files = {"app/views.py": "old", "app/tests/test_v.py": "t", ".sf/run.json": "{}",
             "app/new.html": "n", "app/tests/data.json": "{}"}  # fmt: skip
    for name in files:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "app/views.py").write_text("base")
    git("add", "app/views.py")
    git("commit", "-q", "-m", "base")
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    ws = GitWorkspace(tmp_path)
    assert ws.set_aside_code("시도 1") == ("app/new.html", "app/views.py")
    assert (tmp_path / "app/views.py").read_text() == "base"
    left = {n for n in files if (tmp_path / n).exists()}
    assert left == set(files) - {"app/new.html"}
    assert "시도 1" in git("stash", "list")
    git("stash", "pop", "-q")
    assert (tmp_path / "app/views.py").read_text() == "old"
    assert ws.set_aside_code("x") and ws.set_aside_code("x") == ()


def test_agent_may_not_open_or_kill_servers() -> None:
    """에이전트가 개발 서버를 외부 주소로 열거나 남의 프로세스를 이름으로 죽이지 못한다."""
    template = Path(__file__).parents[1] / "templates/project/opencode.json"
    rules = json.loads(template.read_text(encoding="utf-8"))["permission"]["bash"]
    assert list(rules)[0] == "*"  # 나중 규칙이 이긴다
    assert {k for k, v in rules.items() if v == "deny"} == {
        "*runserver*", "*0.0.0.0*", "*pkill*", "*killall*"
    }  # fmt: skip
