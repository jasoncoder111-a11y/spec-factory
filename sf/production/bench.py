"""자체 평가 세트 규칙 (T-20, F-12, AC-12.1~12.2, 7-cli-spec §5 sf bench).

기준 명세 패키지마다 에이전트를 돌리고, 에이전트에게 보이지 않던 정답 테스트로 채점한다.
모델·프롬프트 조합별로 통과율·재시도·소요 시간·최대 메모리를 묶어 표로 낸다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

DEFAULT_PROMPT = "default"
FEEDBACK_TAIL = 3000
# 프롬프트 템플릿 자리표시자: {task} 기준 명세의 작업 설명, {feedback} 앞 시도의 테스트 출력.
DEFAULT_TEMPLATE = (
    "아래 작업 명세를 읽고 이 폴더의 코드를 구현하라. 명세에 있는 기능만 만든다.\n"
    "이 폴더의 테스트를 지우거나 약하게 바꾸지 않는다. 끝나면 테스트가 통과해야 한다.\n\n"
    "## 작업 명세\n\n{task}\n\n{feedback}"
)


@dataclass(frozen=True)
class BenchCase:
    """조합 하나: 모델, 프롬프트 이름, 기준 명세 패키지."""

    model: str
    prompt: str
    package: str


@dataclass(frozen=True)
class CaseResult:
    """조합 하나의 결과. passed 는 정답 테스트가 모두 통과했는가."""

    case: BenchCase
    answer_passed: int
    answer_total: int
    attempts: int
    seconds: float
    peak_mem_gb: float | None
    error: str | None = None

    @property
    def passed(self) -> bool:
        return (
            self.error is None
            and self.answer_total > 0
            and (self.answer_passed == self.answer_total)
        )

    @property
    def retries(self) -> int:
        return max(self.attempts - 1, 0)


@dataclass(frozen=True)
class BenchRow:
    """모델·프롬프트 조합별 묶음 (7-cli-spec §6 bench data.rows)."""

    model: str
    prompt: str
    cases: int
    pass_rate: float
    retries: int
    seconds: float
    peak_mem_gb: float | None


def bench_prompt(template: str, task: str, feedback: str) -> str:
    """템플릿에 작업 명세와 앞 시도의 실패 출력(끝부분)을 넣는다."""
    tail = feedback[-FEEDBACK_TAIL:]
    note = f"## 앞 시도의 테스트 실패 출력 (끝부분)\n\n```\n{tail}\n```\n" if tail.strip() else ""
    return template.replace("{task}", task.strip()).replace("{feedback}", note)


def bench_rows(results: Iterable[CaseResult]) -> list[BenchRow]:
    """조합별로 묶는다. 최대 메모리는 조합 안의 최댓값, 재시도·시간은 합계."""
    groups: dict[tuple[str, str], list[CaseResult]] = {}
    for result in results:
        groups.setdefault((result.case.model, result.case.prompt), []).append(result)
    rows = []
    for (model, prompt), items in groups.items():
        peaks = [r.peak_mem_gb for r in items if r.peak_mem_gb is not None]
        rows.append(BenchRow(
            model, prompt, len(items),
            sum(r.passed for r in items) / len(items),
            sum(r.retries for r in items),
            round(sum(r.seconds for r in items), 1),
            max(peaks) if peaks else None,
        ))  # fmt: skip
    return rows


def _gb(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}"


def render_results(suite: str, date: str, rows: Iterable[BenchRow],
                   results: Iterable[CaseResult], prompts: Mapping[str, str]) -> str:  # fmt: skip
    """bench/results/<날짜>.md 내용 (AC-12.1)."""
    lines = [
        f"# 자체 평가 결과 {date} · 세트 {suite}",
        "",
        "정답 테스트는 에이전트 작업 폴더에 없다가 채점 때만 들어간다(AC-12.2).",
        "",
        "| 모델 | 프롬프트 | 패키지 수 | 통과율 | 재시도 | 소요 시간(초) | 최대 메모리(GB) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        *(f"| {r.model} | {r.prompt} | {r.cases} | {r.pass_rate:.0%} | {r.retries} | "
          f"{r.seconds:g} | {_gb(r.peak_mem_gb)} |" for r in rows),
        "",
        "## 패키지별",
        "",
        "| 모델 | 프롬프트 | 패키지 | 정답 테스트 | 시도 | 소요 시간(초) | 비고 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        *(f"| {r.case.model} | {r.case.prompt} | {r.case.package} | "
          f"{r.answer_passed}/{r.answer_total} | {r.attempts} | {r.seconds:.1f} | "
          f"{r.error or ''} |" for r in results),
        "",
        "## 프롬프트",
        "",
        *(f"- `{name}`: {len(text)}자" for name, text in prompts.items()),
    ]  # fmt: skip
    return "\n".join(lines) + "\n"
