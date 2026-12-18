"""sf bench: 자체 평가 세트 조립과 출력 (T-20, F-12, AC-12.1~12.2, 7-cli-spec §5).

기준 명세 세트는 공장 저장소 bench/suites/<세트>/ 에 있다(에이전트 작업 폴더에서 보이지 않음).
결과 표는 bench/results/<날짜>.md 에 쓰고, 실행은 run(kind=bench) 로 남긴다.
"""

from __future__ import annotations

import os
import platform
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sf.adapters.store import SqliteBenchRepository
from sf.cli.output import LABELS, Item, Report, header
from sf.cli.project import RUNS_DIR, usage_error
from sf.production.bench import DEFAULT_PROMPT, DEFAULT_TEMPLATE, BenchRow, render_results
from sf.production.ports import BenchSuite, CodingAgent, MemoryProbe
from sf.production.services import BenchPorts, BenchRequest, run_bench

DEFAULT_MODEL = "llamacpp/qwen3.6-35b-a3b"
DEFAULT_URL = "http://127.0.0.1:8081"
DEFAULT_SUITE = "basic"


@dataclass(frozen=True)
class BenchOptions:
    """sf bench 인자와 조립 함수."""

    models: tuple[str, ...]
    prompts_dir: Path | None
    suite: str
    max_retry: int
    bench_root: Path  # 공장 저장소의 bench/
    url: str
    make_suite: Callable[[Path], BenchSuite]
    make_agent: Callable[[str, Path], CodingAgent]
    make_memory: Callable[[], MemoryProbe]
    server_alive: Callable[[str], bool]
    clock: Callable[[], datetime]


def bench_url() -> str:
    """모델 서버 주소: SF_AUTHOR_URL, 없으면 docs/env.md 의 주 모델 포트."""
    return os.environ.get("SF_AUTHOR_URL") or DEFAULT_URL


def load_prompts(folder: Path | None) -> dict[str, str]:
    """--prompts 폴더의 *.md 하나가 프롬프트 하나(이름은 파일 이름). 없으면 기본 프롬프트."""
    if folder is None:
        return {DEFAULT_PROMPT: DEFAULT_TEMPLATE}
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md"))}


def run_bench_command(report: Report, conn: sqlite3.Connection, options: BenchOptions) -> None:
    """조합을 모두 돌리고 표를 report·bench/results 에 남긴다. 서버·세트가 없으면 종료 3."""
    suite_dir = options.bench_root / "suites" / options.suite
    if not suite_dir.is_dir():
        usage_error(report, f"기준 명세 세트가 없습니다: bench/suites/{options.suite}",
                    "bench/suites/ 에 세트를 만든 뒤 sf bench --suite <이름>")  # fmt: skip
        return
    if not options.server_alive(options.url):
        usage_error(report, f"모델 서버가 응답하지 않습니다: {options.url}",
                    "llama-server 를 띄운 뒤 sf bench (docs/env.md §4)")  # fmt: skip
        return
    prompts = load_prompts(options.prompts_dir)
    if not prompts:
        usage_error(report, f"프롬프트 파일(*.md)이 없습니다: {options.prompts_dir}", "sf bench")
        return
    suite = options.make_suite(suite_dir)
    ports = BenchPorts(SqliteBenchRepository(conn), suite, options.make_agent,
                       options.make_memory())  # fmt: skip
    request = BenchRequest(options.suite, report.run_id, platform.node() or "unknown",
                           RUNS_DIR / report.run_id / "bench", options.models, prompts,
                           options.max_retry)  # fmt: skip
    outcome = run_bench(ports, request, options.clock)
    date = options.clock().astimezone().date().isoformat()
    results_file = options.bench_root / "results" / f"{date}.md"
    results_file.parent.mkdir(parents=True, exist_ok=True)
    results_file.write_text(
        render_results(options.suite, date, outcome.rows, outcome.results, prompts), "utf-8"
    )
    for row in outcome.rows:
        report.items.append(Item("pass" if row.pass_rate == 1 else "warn", _row_text(row)))
    for result in outcome.results:
        if result.error:
            report.items.append(Item("warn", f"{result.case.package}: {result.error}"))
    report.data = {
        "suite": options.suite,
        "results_path": f"bench/results/{date}.md",
        "rows": [
            {
                "model": r.model,
                "prompt": r.prompt,
                "cases": r.cases,
                "pass_rate": r.pass_rate,
                "retries": r.retries,
                "seconds": r.seconds,
                "peak_mem_gb": r.peak_mem_gb,
            }
            for r in outcome.rows
        ],  # fmt: skip
    }
    report.next = f"bench/results/{date}.md 를 보고 프롬프트·모델을 고른다"


def _row_text(row: BenchRow) -> str:
    memory = "-" if row.peak_mem_gb is None else f"{row.peak_mem_gb:.1f}GB"
    return (f"{row.model} · {row.prompt} — 통과율 {row.pass_rate:.0%} ({row.cases}개), "
            f"재시도 {row.retries}, {row.seconds:g}초, 최대 메모리 {memory}")  # fmt: skip


def render_bench(report: Report, verbose: bool = False) -> str:
    """조합별 한 줄, 결과 파일, 다음."""
    lines = [header(report), ""]
    lines.extend(f"{LABELS[i.verdict]} {i.message}" for i in report.items)
    if "results_path" in report.data:
        lines.append(f"결과: {report.data['results_path']}")
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)
