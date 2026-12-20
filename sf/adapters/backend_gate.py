"""백엔드 마감 관문 어댑터: BackendProject 구현 (T-19, PRD §7.2, F-13).

검사는 이슈 관문 도구(IssueGateTools)의 검사 1·5·7·8·10·12·14 를 그대로 쓴다.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sf.adapters.django_backend import DjangoBackend
from sf.adapters.process import FolderRunner, run_in
from sf.adapters.tools import OPENGREP_RULES, Inspect, IssueGateTools
from sf.gate.backend import BACKEND_CHECKS, BackendChecks, GateCheck
from sf.production.ports import CheckOutcome

MAX_SOURCE_BYTES = 200_000


def _gate_check(c: CheckOutcome) -> GateCheck:
    verdict = c.verdict if c.verdict in ("pass", "fail", "warn") else "fail"
    return GateCheck(c.check_no, c.name, c.tool, c.tool_version, verdict,  # type: ignore[arg-type]
                     c.metric, c.output_path)  # fmt: skip


class BackendGateTools:
    """대상 프로젝트(root)의 backend 를 마감 관문으로 검사한다."""

    def __init__(
        self,
        root: Path,
        runner: FolderRunner = run_in,
        inspect: Inspect = DjangoBackend,
        rules: Path = OPENGREP_RULES,
    ) -> None:
        self._root = root.resolve()
        self._gate = IssueGateTools(self._root, (), runner, inspect, rules)
        self._gate.sync_scope = "full"  # 마감 관문은 스웨거·schema.sql 과 차이 0 (PRD §7.2)
        self._inspect = inspect

    def head(self) -> str:
        run = self._gate.tools.git("rev-parse", "HEAD")
        return run.text.strip() if run.code == 0 else "unknown"

    def check(self, out_dir: Path) -> BackendChecks:
        checks = tuple(_gate_check(c) for c in self._gate.run_checks(out_dir, BACKEND_CHECKS))
        kinds = self._gate.licenses
        return BackendChecks(
            checks,
            tuple(name for name, kind in kinds if kind == "forbidden"),
            tuple(name for name, kind in kinds if kind == "unknown"),
        )

    def sources(self) -> dict[str, str]:
        backend = self._gate.tools.backend
        found: dict[str, str] = {}
        for path in sorted((backend / "apps").rglob("*.py")):
            rel = path.relative_to(backend)
            if {"migrations", "tests"} & set(rel.parts) or path.stat().st_size > MAX_SOURCE_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if text.strip():
                found[path.relative_to(self._root).as_posix()] = text
        return found

    def openapi(self) -> Mapping[str, Any]:
        return self._inspect(self._gate.tools.backend).openapi()

    def write(self, rel_path: str, text: str) -> str:
        target = self._root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return rel_path
