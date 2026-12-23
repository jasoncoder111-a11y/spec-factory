"""관문 도구 어댑터: IssueGate 구현 (T-15, PRD §7.2 검사 1~15, F-07, AC-07.2~07.4).

검사마다 도구를 부르고 원본 출력을 out_dir/check-<번호>.txt 에 남긴다(NFR-06). 판정은 도구의
결과만으로 한다(AC-07.3). 도구가 없으면 그 검사는 실패다(통과로 치지 않는다).
공장 자체 검사(9·10·11·13·15)의 규칙은 sf.gate 의 순수 함수가 맡는다.
"""

from __future__ import annotations

import json
import shutil
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from sf.adapters.django_backend import BackendInspectionError, DjangoBackend
from sf.adapters.process import FolderRunner, ProcessLimitExceeded, run_in
from sf.gate.domain import ENT_RE
from sf.gate.ports import BackendInspector
from sf.gate.protection import FileChange, protection_findings
from sf.gate.scans import (
    COVERAGE_MIN,
    ScanFinding,
    classify_license,
    coverage_total,
    external_url_findings,
    license_findings,
    secret_findings,
    trace_findings,
)
from sf.gate.services import check_doc_sync
from sf.production.ports import CheckOutcome, GateOutcome, GateRequest

GATE_TIMEOUT = 1800.0
MAX_FILE_BYTES = 1_000_000
STRUCTURE_LIMITS = (
    "--select", "C901,PLR0913,PLR0915",
    "--config", "lint.mccabe.max-complexity=10",
    "--config", "lint.pylint.max-args=5",
    "--config", "lint.pylint.max-statements=50",
)  # fmt: skip
_VENVS = (Path("backend/.venv/bin"), Path(".venv/bin"))
# 공장 자체 Opengrep 규칙 (T-19, 기획서 D-09). 공장 저장소의 rules/opengrep.
OPENGREP_RULES = Path(__file__).resolve().parents[2] / "rules" / "opengrep"
_DOC_FILES = {
    "7-swagger.json": "7-swagger.json",
    "schema.sql": "schema.sql",
    "6-erd.md": "6-erd.md",
}

Inspect = Callable[[Path], BackendInspector]
Head = tuple[int, str, str, str]
# sf.production.services.TestFilter 와 같은 모양 (어댑터가 서비스를 import 하지 않게 직접 적는다)
DraftFilter = Callable[[Mapping[str, str]], tuple[str, ...]]
DRAFT_REASON_LINES = 20
# 테스트는 구현보다 먼저 쓴다. 아직 없는 이름·모듈·인자 오류는 테스트 단계에서 보지 않는다
PENDING_CODE_ERRORS = ("attr-defined", "name-defined", "import-not-found", "call-arg")


@dataclass(frozen=True)
class _Run:
    """명령 한 번의 결과. code 가 None 이면 실행하지 못했다(도구 없음·시간 초과)."""

    code: int | None
    text: str


# 사람 작성 시도에서 경고로 바뀌는 테스트 보호 규칙. 보호 파일·커버리지 제외는 그대로 실패다.
HUMAN_TEST_RULES = frozenset({"테스트 삭제", "skip 추가", "단언 약화"})


@dataclass(frozen=True)
class _Context:
    """검사 입력. protected 는 테스트 작성 커밋 이후 바뀐 파일(검사 13),
    issue 는 main 에서 갈라진 뒤 이 이슈가 바꾼 파일(검사 11)이다."""

    out_dir: Path
    request: GateRequest
    protected: tuple[FileChange, ...]
    issue: tuple[FileChange, ...]
    tracked: Mapping[str, str]


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:120] if lines else ""


def _findings_text(findings: list[ScanFinding]) -> str:
    return "\n".join(f"{f.path}:{f.line or '-'} {f.message}" for f in findings) or "위반 없음"


def _outcome(ctx: _Context, head: Head, verdict: str, metric: str, text: str) -> CheckOutcome:
    no, name, tool, version = head
    path = ctx.out_dir / f"check-{no:02d}.txt"
    path.write_text(text, encoding="utf-8")
    return CheckOutcome(no, name, tool, version, verdict, metric or None, str(path))


def _command_check(ctx: _Context, head: Head, *runs: _Run) -> CheckOutcome:
    """모든 명령이 0 으로 끝나야 통과. 지표는 처음 실패한 명령(없으면 마지막)의 끝 줄."""
    failed = [run for run in runs if run.code != 0]
    text = "\n".join(run.text for run in runs)
    metric = _last_line(failed[0].text if failed else runs[-1].text) or (
        "출력 없음" if failed else "이상 없음"
    )
    return _outcome(ctx, head, "fail" if failed else "pass", metric, text)


def _scan(ctx: _Context, head: Head, findings: list[ScanFinding]) -> CheckOutcome:
    metric = f"위반 {len(findings)}건" if findings else "위반 0"
    return _outcome(ctx, head, "fail" if findings else "pass", metric, _findings_text(findings))


class _Tools:
    """대상 프로젝트에서 명령을 부르는 도우미: 도구 찾기, 실행, 버전, git."""

    def __init__(self, root: Path, runner: FolderRunner) -> None:
        self.root = root.resolve()
        self.env_root = self.root  # 가상환경을 찾을 폴더. 재현 실행은 코드와 다른 폴더다 (T-32)
        self.backend = self.root / "backend" if (self.root / "backend").is_dir() else self.root
        self._run = runner
        self._versions: dict[str, str] = {}

    def bin(self, tool: str) -> str | None:
        """프로젝트 가상환경 → 공장 가상환경 → PATH 순으로 찾는다."""
        for folder in (*(self.env_root / v for v in _VENVS), Path(sys.executable).parent):
            if (folder / tool).is_file():
                return str(folder / tool)
        return shutil.which(tool)

    def has_venv(self) -> bool:
        return any((self.env_root / v / "python").is_file() for v in _VENVS)

    def python(self) -> str:
        return self.bin("python") or sys.executable

    def exec(self, args: list[str], cwd: Path | None = None) -> _Run:
        try:
            result = self._run(args, cwd or self.backend, GATE_TIMEOUT)
        except subprocess.TimeoutExpired:
            return _Run(None, f"시간 초과 ({GATE_TIMEOUT:.0f}초): {' '.join(args[:3])}\n")
        except ProcessLimitExceeded as exc:
            return _Run(None, f"{exc}: {' '.join(args[:3])}\n")
        except OSError as exc:
            return _Run(None, f"실행 불가: {exc}\n")
        return _Run(result.returncode, result.stdout + result.stderr)

    def tool(self, tool: str, *args: str) -> _Run:
        path = self.bin(tool)
        return self.exec([path, *args]) if path else _Run(None, f"도구 없음: {tool}\n")

    def module(self, module: str, *args: str) -> _Run:
        return self.exec([self.python(), "-m", module, *args])

    def _version(self, key: str, args: list[str]) -> str:
        if key not in self._versions:
            run = self.exec(args) if args[0] else _Run(None, "")
            words = [w.strip(",()") for w in run.text.split()]
            found = next((w for w in words if w[:1].isdigit()), "unknown")
            self._versions[key] = found if run.code == 0 else "unknown"
        return self._versions[key]

    def tool_version(self, tool: str) -> str:
        return self._version(tool, [self.bin(tool) or "", "--version"])

    def module_version(self, module: str) -> str:
        return self._version(module, [self.python(), "-m", module, "--version"])

    def git(self, *args: str) -> _Run:
        return self.exec(["git", *args], self.root)

    def read(self, path: str) -> str | None:
        file = self.root / path
        if not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
            return None
        try:
            return file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return None


def _branch_point(tools: _Tools) -> str | None:
    merged = tools.git("merge-base", "HEAD", "main")
    return merged.text.strip() or None if merged.code == 0 else None


def _changes(tools: _Tools, base: str | None) -> tuple[FileChange, ...]:
    """base 에서 HEAD 까지 바뀐 파일. base 가 없으면 빈 목록."""
    if not base:
        return ()
    names = tools.git("diff", "--name-only", "--no-renames", base, "HEAD")
    changes = []
    for path in names.text.splitlines() if names.code == 0 else []:
        old = tools.git("show", f"{base}:{path}")
        changes.append(FileChange(path, old.text if old.code == 0 else None, tools.read(path)))
    return tuple(changes)


def _tracked(tools: _Tools) -> dict[str, str]:
    listed = tools.git("ls-files")
    files = {}
    for path in listed.text.splitlines() if listed.code == 0 else []:
        text = tools.read(path)
        if text is not None:
            files[path] = text
    return files


class IssueGateTools:
    """대상 프로젝트(root)에서 이슈 관문 검사 1~15를 돈다. protect 는 sf.toml [protect] files."""

    def __init__(
        self,
        root: Path,
        protect: tuple[str, ...] = (),
        runner: FolderRunner = run_in,
        inspect: Inspect = DjangoBackend,
        rules: Path = OPENGREP_RULES,
    ) -> None:
        self._t = _Tools(root, runner)
        # 검사 12 범위: 이슈 관문은 partial(아직 만들지 않은 것 넘김), 마감 관문은 full (T-21)
        self.sync_scope = "partial"
        self._protect = protect
        self._inspect = inspect
        self._rules = rules
        self.licenses: list[tuple[str, str]] = []  # 마지막 검사 10 의 (패키지, 라이선스 분류)

    def _c01_tests(self, ctx: _Context) -> CheckOutcome:
        run = self._t.module("coverage", "run", "-m", "pytest", "-q")
        return _command_check(ctx, (1, "테스트", "pytest", self._t.module_version("pytest")), run)

    def _c02_coverage(self, ctx: _Context) -> CheckOutcome:
        run = self._t.module("coverage", "report")
        total = coverage_total(run.text) if run.code == 0 else None
        head = (2, "커버리지", "coverage", self._t.module_version("coverage"))
        verdict = "pass" if total is not None and total >= COVERAGE_MIN else "fail"
        return _outcome(ctx, head, verdict, f"{total:g}%" if total is not None else "측정 없음",
                        run.text)  # fmt: skip

    def _c03_lint(self, ctx: _Context) -> CheckOutcome:
        head = (3, "형식·린트", "ruff", self._t.tool_version("ruff"))
        check, fmt = (
            self._t.tool("ruff", "check", "."),
            self._t.tool("ruff", "format", "--check", "."),
        )
        return _command_check(ctx, head, check, fmt)

    def _c04_types(self, ctx: _Context) -> CheckOutcome:
        run = self._t.module("mypy", ".")
        return _command_check(ctx, (4, "타입", "mypy", self._t.module_version("mypy")), run)

    def _c05_structure(self, ctx: _Context) -> CheckOutcome:
        """레이어 계약과 복잡도·인자·문장 상한 (AC-07.4, BR-29). 위반 위치·규칙이 출력에 남는다."""
        layers = self._t.tool("lint-imports")
        limits = self._t.tool("ruff", "check", "--output-format", "concise", *STRUCTURE_LIMITS, ".")
        version = f"{self._t.tool_version('lint-imports')}+{self._t.tool_version('ruff')}"
        return _command_check(ctx, (5, "구조 규칙", "import-linter+ruff", version), layers, limits)

    def _c06_migrations(self, ctx: _Context) -> CheckOutcome:
        python = self._t.python()
        made = self._t.exec([python, "manage.py", "makemigrations", "--check", "--dry-run"])
        checked = self._t.exec([python, "manage.py", "check", "--fail-level", "WARNING"])
        head = (6, "마이그레이션", "django", self._t.module_version("django"))
        return _command_check(ctx, head, made, checked)

    def _c07_security(self, ctx: _Context) -> CheckOutcome:
        """Bandit 높음 등급 + Opengrep 자체 규칙(Django·OWASP, 기획서 D-09)."""
        bandit = self._t.tool("bandit", "-q", "-r", ".", "-lll", "-x", "./.venv,./node_modules")
        opengrep = self._t.tool(
            "opengrep",
            "scan",
            "--config",
            str(self._rules),
            "--error",
            "--quiet",
            "--exclude",
            ".venv",
            "--exclude",
            "node_modules",
            ".",
        )
        version = f"{self._t.tool_version('bandit')}+{self._t.tool_version('opengrep')}"
        return _command_check(ctx, (7, "보안 정적 분석", "bandit+opengrep", version),
                              bandit, opengrep)  # fmt: skip

    def _c08_audit(self, ctx: _Context) -> CheckOutcome:
        run = self._t.tool("pip-audit", "-r", "requirements/base.txt", "--progress-spinner", "off")
        head = (8, "의존성 취약점", "pip-audit", self._t.tool_version("pip-audit"))
        return _command_check(ctx, head, run)

    def _c09_secrets(self, ctx: _Context) -> CheckOutcome:
        return _scan(ctx, (9, "비밀값", "sf", "t15"), secret_findings(ctx.tracked))

    def _c10_licenses(self, ctx: _Context) -> CheckOutcome:
        run = self._t.module("piplicenses", "--format=json")
        head = (10, "라이선스", "pip-licenses", self._t.module_version("piplicenses"))
        try:
            rows = json.loads(run.text) if run.code == 0 else None
        except ValueError:
            rows = None
        if not isinstance(rows, list):
            return _outcome(ctx, head, "fail", "pip-licenses 결과 없음", run.text)
        packages = [(str(r.get("Name", "")), str(r.get("License", ""))) for r in rows]
        self.licenses = [(name, classify_license(lic)) for name, lic in packages]
        return _scan(ctx, head, list(license_findings(packages)))

    def _c11_trace(self, ctx: _Context) -> CheckOutcome:
        changed = {c.path: c.after for c in ctx.issue if c.after is not None}
        findings = trace_findings(changed, ctx.request.related)
        return _scan(ctx, (11, "추적성", "sf", "t15"), findings)

    def _c12_doc_sync(self, ctx: _Context) -> CheckOutcome:
        head = (12, "문서 동기화", "drf-spectacular", "t18")
        docs_dir = self._t.root / "docs"
        docs = {k: (docs_dir / f).read_text(encoding="utf-8")
                for k, f in _DOC_FILES.items() if (docs_dir / f).is_file()}  # fmt: skip
        ents = set(ENT_RE.findall(docs.get("6-erd.md", "")))
        try:
            report = check_doc_sync(self._inspect(self._t.backend), docs, ents,
                                    partial=self.sync_scope == "partial")  # fmt: skip
        except BackendInspectionError as exc:
            return _outcome(ctx, head, "fail", "백엔드 조회 실패", str(exc))
        findings = [ScanFinding(f.check_no, f.target, None, f.problem) for f in report.findings]
        return _scan(ctx, head, findings)

    def _c13_protection(self, ctx: _Context) -> CheckOutcome:
        found = protection_findings(ctx.protected, self._protect)
        findings = [ScanFinding(13, f.path, f.line, f"{f.rule}: {f.message}") for f in found]
        head = (13, "테스트 보호", "sf", "t15")
        human_ok = ctx.request.human and all(f.rule in HUMAN_TEST_RULES for f in found)
        if findings and human_ok:
            # 에이전트가 쓴 테스트가 틀렸을 때 사람만 고칠 수 있다. 실패 대신 경고로 남긴다.
            # 기준은 테스트 작성 커밋이라 에이전트가 바꾼 것도 섞인다. 검토자가 볼 목록으로 넘긴다.
            listed = _findings_text(findings)
            text = "사람이 고친 테스트 (BR-21 사람 예외)\n" + listed
            passed = _outcome(ctx, head, "warn", f"사람이 고친 테스트 {len(findings)}건", text)
            return replace(passed, warnings=tuple(listed.splitlines()))
        return _scan(ctx, head, findings)

    def _c14_excel(self, ctx: _Context) -> CheckOutcome:
        head = (14, "엑셀 왕복", "pytest", self._t.module_version("pytest"))
        backend = self._t.backend
        dirs = sorted(str(p.relative_to(backend)) for p in backend.glob("apps/*/tests/excel"))
        if not dirs:
            return _outcome(ctx, head, "warn", "엑셀 시험 없음", "apps/*/tests/excel 없음\n")
        return _command_check(ctx, head, self._t.module("pytest", "-q", *dirs))

    def _c15_offline(self, ctx: _Context) -> CheckOutcome:
        findings = external_url_findings(ctx.tracked)
        return _scan(ctx, (15, "외부 연결 금지", "sf", "t15"), findings)

    def _steps(self) -> dict[int, Callable[[_Context], CheckOutcome]]:
        steps = (
            self._c01_tests, self._c02_coverage, self._c03_lint, self._c04_types,
            self._c05_structure, self._c06_migrations, self._c07_security, self._c08_audit,
            self._c09_secrets, self._c10_licenses, self._c11_trace, self._c12_doc_sync,
            self._c13_protection, self._c14_excel, self._c15_offline,
        )  # fmt: skip
        return dict(enumerate(steps, start=1))

    def check(self, out_dir: Path, request: GateRequest) -> GateOutcome:
        out_dir.mkdir(parents=True, exist_ok=True)
        point = _branch_point(self._t)
        base = request.base or point
        ctx = _Context(out_dir, request, _changes(self._t, base), _changes(self._t, point),
                       _tracked(self._t))  # fmt: skip
        checks = tuple(step(ctx) for step in self._steps().values())
        return GateOutcome(all(c.verdict != "fail" for c in checks), checks)

    def run_checks(self, out_dir: Path, numbers: tuple[int, ...]) -> tuple[CheckOutcome, ...]:
        """변경과 무관한 검사만 골라 돈다 (백엔드 마감 관문, T-19). 11·13 은 고르지 않는다."""
        out_dir.mkdir(parents=True, exist_ok=True)
        ctx = _Context(out_dir, GateRequest(None, ()), (), (), _tracked(self._t))
        steps = self._steps()
        return tuple(steps[n](ctx) for n in numbers)

    @property
    def tools(self) -> _Tools:
        return self._t


def _draft_reason(label: str, run: _Run) -> tuple[str, ...]:
    if run.code == 0:
        return ()
    lines = [line for line in run.text.splitlines() if line.strip()][:DRAFT_REASON_LINES]
    return (f"{label}: " + ("\n".join(lines) or "출력 없음"),)


def _ignored_codes() -> list[str]:
    return [arg for code in PENDING_CODE_ERRORS for arg in ("--disable-error-code", code)]


def lint_drafts(root: Path, runner: FolderRunner = run_in) -> DraftFilter:
    """테스트 초안(.py)을 ruff 로 고치고, 남은 린트·형식·타입 오류를 사유로 낸다 (T-22).

    시범 실행에서 테스트 단계가 커밋한 테스트에 ruff(E501 등)·mypy 오류가 남았고, 구현 단계는
    테스트를 고칠 수 없어(BR-21, 검사 13) 관문 검사 3·4를 통과하지 못했다. 그래서 커밋 전에
    ruff format → ruff check --fix 로 고칠 수 있는 것은 고치고, 남은 것은 거른다.
    mypy 는 아직 구현이 없어 나는 오류(PENDING_CODE_ERRORS)를 빼고 본다. 그 탓에 테스트 코드
    자체의 attr-defined 실수(T-05)는 여기서 못 잡고 관문 검사 4에서 드러난다.
    """
    tools = _Tools(root, runner)

    def check(files: Mapping[str, str]) -> tuple[str, ...]:
        paths = []
        for name in files:
            path = tools.root / name
            if path.suffix == ".py" and path.is_relative_to(tools.backend):
                paths.append(str(path.relative_to(tools.backend)))
        if not paths:
            return ()
        tools.tool("ruff", "format", *paths)
        tools.tool("ruff", "check", "--fix", *paths)
        return (
            _draft_reason("린트", tools.tool("ruff", "check", "--output-format", "concise", *paths))
            + _draft_reason("형식", tools.tool("ruff", "format", "--check", *paths))
            + _draft_reason("타입", tools.module("mypy", *_ignored_codes(), *paths))
        )

    return check
