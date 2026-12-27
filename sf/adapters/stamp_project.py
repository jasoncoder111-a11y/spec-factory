"""sf stamp 의 프로젝트 쪽: 찍기, 마이그레이션, 채점 도구, 확인 검사 (T-35)."""

from __future__ import annotations

import keyword
import re
import subprocess  # nosec B404 (예외 이름만 쓴다)
from pathlib import Path

from sf.adapters.process import FolderRunner, ProcessLimitExceeded, run_in
from sf.adapters.slot_workspace import CHECK_TIMEOUT, DjangoSlotWorkspace, ToolFailed, stamp_app
from sf.adapters.tools import IssueGateTools
from sf.production.excel_tests import EXCEL_TESTS
from sf.production.ports import CheckOutcome
from sf.production.rule_tests import RULE_TESTS
from sf.production.slot_text import empty_slots
from sf.production.stamp import StampRefused

DOCS = ("1-domain-definition.md", "6-erd.md", "7-swagger.json")
# PRD §7.2: 테스트, 형식·린트, 타입, 구조 규칙, 마이그레이션, 문서 동기화
CHECKS = (1, 3, 4, 5, 6, 12)
_TOOLS = ("python", "ruff", "mypy", "pytest")
_APP_RE = re.compile(r"[a-z][a-z0-9_]*")
_STAMPED = "공장이 명세에서 찍은 코드다"


class DjangoStampProject:
    """root 는 sf.toml 이 있는 폴더, app 은 backend/apps/ 아래에 둘 앱 이름이다."""

    def __init__(self, root: Path, app: str, runner: FolderRunner = run_in) -> None:
        self._root = root
        self._app = app
        self._backend = root / "backend"
        self._folder = self._backend / "apps" / app
        self._tools = self._backend / ".venv" / "bin"
        self._run = runner

    def stamp(self) -> int:
        self._ready()
        dirty = self._uncommitted()
        stamped = [self._folder.glob(name) for name in ("*.py", RULE_TESTS, EXCEL_TESTS)]
        old = [path for found in stamped for path in found]
        before = {path: path.read_bytes() for path in old}
        written = stamp_app(self._root, self._app, self._tools, self._run)
        rules = self._folder / "rules.py"
        if not empty_slots(rules.read_text(encoding="utf-8")):
            self.slots().save(rules.read_text(encoding="utf-8"))
        lost = [p for p in written if p in before and p in dirty and p.read_bytes() != before[p]]
        if lost:
            self._restore(before, written)
            names = ", ".join(path.name for path in lost)
            raise StampRefused(
                f"커밋하지 않은 수정이 사라지게 되어 되돌렸습니다: {names}",
                f"수정을 커밋하거나 되돌린 뒤 sf stamp {self._app}",
            )
        self._migrate()
        return len(written)

    def slots(self) -> DjangoSlotWorkspace:
        return DjangoSlotWorkspace(self._backend, self._app, self._tools, self._run)

    def verify(self, out_dir: Path) -> tuple[CheckOutcome, ...]:
        return IssueGateTools(self._root, runner=self._run).run_checks(out_dir, CHECKS)

    def _ready(self) -> None:
        again = f"sf stamp {self._app}"
        if not _APP_RE.fullmatch(self._app) or keyword.iskeyword(self._app) or self._app == "core":
            raise StampRefused(
                f"쓸 수 없는 앱 이름: '{self._app}' (영문 소문자·숫자·밑줄, core 제외)",
                "sf stamp <앱 이름>",
            )
        missing = [name for name in DOCS if not (self._root / "docs" / name).is_file()]
        if missing:
            raise StampRefused(f"명세가 없습니다: docs/{', docs/'.join(missing)}", again)
        absent = [name for name in _TOOLS if not (self._tools / name).is_file()]
        if absent:
            raise StampRefused(
                f"backend/.venv 에 도구가 없습니다: {', '.join(absent)}",
                f"backend/.venv 를 만들고 requirements/dev.txt 를 설치한 뒤 {again}",
            )
        models = self._folder / "models.py"
        if models.is_file() and _STAMPED not in models.read_text(encoding="utf-8"):
            raise StampRefused(
                f"공장이 찍은 앱이 아닙니다: backend/apps/{self._app}", "다른 앱 이름으로 sf stamp"
            )

    def _uncommitted(self) -> set[Path]:
        args = ["git", "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all"]
        done = run_in([*args, "--", str(self._folder)], self._root, CHECK_TIMEOUT)
        if done.returncode != 0:
            raise StampRefused(
                f"git 상태를 읽지 못했습니다: {done.stderr.strip()[-200:]}",
                "git 저장소인 프로젝트에서 실행",
            )
        return {self._root / entry[3:] for entry in done.stdout.split("\0") if entry}

    def _restore(self, before: dict[Path, bytes], written: list[Path]) -> None:
        for path in written:
            if path in before:
                path.write_bytes(before[path])
            else:
                path.unlink()

    def _migrate(self) -> None:
        command = [str(self._tools / "python"), "manage.py", "makemigrations", self._app]
        try:
            done = self._run([*command, "--noinput"], self._backend, CHECK_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired, ProcessLimitExceeded) as exc:
            raise ToolFailed(f"makemigrations: {exc}") from exc
        if done.returncode != 0:
            output = (done.stdout + done.stderr).strip()
            raise StampRefused(
                f"마이그레이션을 만들지 못했습니다: {output[-600:]}",
                f"backend 에서 python manage.py makemigrations {self._app} 를 직접 돌린 뒤 "
                f"sf stamp {self._app}",
            )
