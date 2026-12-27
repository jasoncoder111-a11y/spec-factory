"""찍은 앱의 파일과 채점 도구: SlotWorkspace 포트 구현, 앱 파일 쓰기 (T-35 시제품)."""

from __future__ import annotations

import ast
import re
import subprocess  # nosec B404 (예외 이름만 쓴다)
from pathlib import Path

from sf.adapters.process import FolderRunner, ProcessLimitExceeded, run_in
from sf.production.app_files import render_app, wire_contract, wire_settings, wire_urls
from sf.production.slot_fill import CheckReport
from sf.production.slot_text import carry_over, empty_slots

CHECK_TIMEOUT = 240.0
_NO_CACHE = ("-p", "no:cacheprovider")
_FAILED_RE = re.compile(r"^_{3,} (?:ERROR at \w+ of )?(\w+)(?:\[.*?\])? _{3,}$", re.MULTILINE)
_KEPT_RE = re.compile(r"E  |>|apps/|    ")
_WIRED = (
    ("config/settings/base.py", wire_settings),
    ("config/urls.py", wire_urls),
    (".importlinter", wire_contract),
)


class ToolFailed(Exception):
    """채점 도구를 돌리지 못했다. 모델의 잘못이 아니므로 시도로 세지 않는다."""


def _brief(output: str) -> str:
    kept = [line[:300] for line in output.splitlines() if _KEPT_RE.match(line)]
    return "\n".join(kept)[-700:]


class DjangoSlotWorkspace:
    """backend/apps/<앱> 의 rules.py. tools 는 프로젝트 가상환경의 bin 폴더다."""

    def __init__(self, backend: Path, app: str, tools: Path, runner: FolderRunner = run_in) -> None:
        self._backend = backend
        self._app = app
        self._folder = backend / "apps" / app
        self._rules = self._folder / "rules.py"
        self._tools = tools
        self._run = runner

    def models(self) -> str:
        return (self._folder / "models.py").read_text(encoding="utf-8")

    def rules(self) -> str:
        return self._rules.read_text(encoding="utf-8")

    def save(self, text: str) -> None:
        """본문을 남기고 형식을 맞춘다. 빈칸이 다 차면 안 쓴 import 를 치운다."""
        self._rules.write_text(text, encoding="utf-8")
        if not empty_slots(text):
            self._tool("ruff", "check", "-q", "--fix", "--select", "F401", str(self._rules))
        self._tool("ruff", "format", str(self._rules))

    def check(self, text: str) -> CheckReport:
        before = self._rules.read_bytes()
        try:
            self._rules.write_text(text, encoding="utf-8")
            return self._checked()
        except subprocess.TimeoutExpired:
            return CheckReport("시간 초과", f"검사가 {CHECK_TIMEOUT:.0f}초 안에 끝나지 않는다")
        except ProcessLimitExceeded as exc:
            return CheckReport("프로세스 초과", str(exc))
        finally:
            self._rules.write_bytes(before)

    def test_source(self, name: str) -> str:
        for path in sorted((self._folder / "tests").rglob("test_*.py")):
            source = path.read_text(encoding="utf-8")
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.FunctionDef) and node.name == name:
                    return ast.get_source_segment(source, node) or ""
        return ""

    def _tool(self, tool: str, *args: str) -> tuple[int, str]:
        try:
            done = self._run([str(self._tools / tool), *args], self._backend, CHECK_TIMEOUT)
        except OSError as exc:
            raise ToolFailed(f"{tool} 실행 불가: {exc}") from exc
        return done.returncode, done.stdout + done.stderr

    def _checked(self) -> CheckReport:
        self._tool("ruff", "format", str(self._rules))
        # 아직 안 쓴 import 는 빈칸이 남아 있어서 생긴다.
        lint = ("ruff", "check", "--ignore", "F401", str(self._rules))
        for command in (lint, ("mypy", ".")):
            code, output = self._tool(*command)
            if code != 0:
                return CheckReport(command[0], output[-2000:])
        tests = ("pytest", "-q", "--no-cov", *_NO_CACHE, "--tb=short", "--show-capture=no")
        code, output = self._tool(*tests, f"apps/{self._app}")
        if code not in (0, 1):
            raise ToolFailed(f"pytest 종료 코드 {code}: {output[-1500:]}")
        parts = _FAILED_RE.split(output.split("short test summary", 1)[0])
        failures: dict[str, str] = {}
        for name, text in zip(parts[1::2], parts[2::2], strict=True):
            failures.setdefault(name, _brief(text))
        return CheckReport("pytest", "", failures)


def stamp_app(project: Path, app: str, tools: Path, runner: FolderRunner = run_in) -> list[Path]:
    """명세(docs/)에서 앱을 찍어 넣고 설정에 연결한다. 이미 채운 빈칸은 옮겨 담는다."""
    docs, backend = project / "docs", project / "backend"
    names = ("6-erd.md", "7-swagger.json", "1-domain-definition.md")
    files = render_app(app, *((docs / name).read_text(encoding="utf-8") for name in names))
    folder = backend / "apps" / app
    packages = {folder, folder / "migrations", folder / "tests"}
    for package in packages | {(folder / name).parent for name in files}:
        package.mkdir(parents=True, exist_ok=True)
        (package / "__init__.py").touch()
    rules = folder / "rules.py"
    if rules.is_file():
        files["rules.py"] = carry_over(rules.read_text(encoding="utf-8"), files["rules.py"])
    written = [folder / name for name in files]
    for path, text in zip(written, files.values(), strict=True):
        path.write_text(text, encoding="utf-8")
    for name, wire in _WIRED:
        path = backend / name
        path.write_text(wire(path.read_text(encoding="utf-8"), app), encoding="utf-8")
    targets = [str(path) for path in written]
    for command in (["format", "-q"], ["check", "-q", "--fix", "--select", "I"], ["format", "-q"]):
        done = runner([str(tools / "ruff"), *command, *targets], backend, CHECK_TIMEOUT)
        if done.returncode != 0:
            raise ToolFailed(f"ruff {command[0]}: {(done.stdout + done.stderr)[-1500:]}")
    return written
