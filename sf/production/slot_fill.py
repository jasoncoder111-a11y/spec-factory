"""로컬 모델이 규칙 빈칸을 하나씩 채운다. 통과한 답만 rules.py 에 남긴다."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from sf.production.ports import ChatMessage, ModelServer
from sf.production.slot_text import answer_body, empty_slots, fill, owes, slot_view, with_stubs

MAX_TRIES = 4
MAX_TOKENS = 6000  # 생각하는 모델은 답보다 생각에 더 쓴다 (gpt-oss-20b 는 한 답에 1,200~4,800)
_SHOWN_FAILURES = 3
_SHOWN_TESTS = 2
_KEPT_DETAIL = 600

SYSTEM = """너는 Django 개발자다. 공장이 만든 rules.py 에서 지정한 함수 하나의 본문만 채운다.
- 함수 이름, 인자, 반환 타입을 바꾸지 않는다. 다른 함수는 신경 쓰지 않는다.
- 새 import 와 새 최상위 이름을 만들지 않는다. rules.py 위쪽에 import 된 이름만 쓴다.
- 함수 설명에 적힌 규칙만 빠짐없이 지키고, 없는 기능을 더하지 않는다. 한 줄은 100자 이하다.
- changes 의 외래 키 값은 번호가 아니라 모델 객체다.
- changes 에는 바꾸는 필드만 들어 있다. 이 규칙과 상관없는 수정은 막지 않는다.
- 규칙 위반은 raise BusinessRuleViolation(문구, br_id="BR-xx") 로 알린다. \
문구는 설명에 적힌 글자 그대로 쓴다.
- 외래 키를 거꾸로 따라갈 때는 models.py 의 related_name 을 쓴다.
- 완성한 함수 전체를 ```python 블록 하나로만 답한다."""


class NotReady(Exception):
    """빈칸을 채우기 전부터 검사가 떨어진다. 모델의 잘못이 아니므로 시작하지 않는다."""


@dataclass(frozen=True)
class CheckReport:
    """채점 결과. 형식·타입 검사에서 멈췄으면 error, 시험까지 갔으면 failures(시험 이름 → 출력)."""

    stage: str
    error: str = ""
    failures: Mapping[str, str] = field(default_factory=dict)


class SlotWorkspace(Protocol):
    """찍은 앱 하나. check 는 본문을 잠깐 넣어 채점하고 원래대로 돌려놓는다."""

    def models(self) -> str: ...

    def rules(self) -> str: ...

    def save(self, text: str) -> None: ...

    def check(self, text: str) -> CheckReport: ...

    def test_source(self, name: str) -> str: ...


@dataclass(frozen=True)
class SlotResult:
    """빈칸 하나의 결과. reasons 는 떨어진 시도마다의 까닭."""

    name: str
    passed: bool
    tries: int
    reasons: tuple[str, ...]


Progress = Callable[[SlotResult], None]


@dataclass(frozen=True)
class _Verdict:
    reason: str
    detail: str = ""
    tests: tuple[str, ...] = ()


def _judge(work: SlotWorkspace, name: str, body: str, known: Mapping[str, str]) -> _Verdict | None:
    """통과면 None. 되던 시험이 깨지거나 이 빈칸 몫의 시험이 떨어지면 탈락이다."""
    rules = work.rules()
    report = work.check(with_stubs(fill(rules, name, body)))
    if report.error:
        return _Verdict(report.stage, report.error)
    bad = {
        test: output
        for test, output in report.failures.items()
        if test not in known or owes(rules, name, test, output)
    }
    if not bad:
        return None
    shown = "\n".join(f"{t}:\n{output}" for t, output in list(bad.items())[:_SHOWN_FAILURES])
    return _Verdict(report.stage, shown, tuple(bad))


def _question(work: SlotWorkspace, name: str) -> str:
    return (
        f"## models.py\n```python\n{work.models()}```\n\n"
        f"## rules.py\n```python\n{slot_view(work.rules(), name)}```\n\n"
        f"## 할 일\n`{name}` 본문을 채워라."
    )


def _again(work: SlotWorkspace, answer: str, verdict: _Verdict) -> str:
    shown = answer.replace("```python", "").replace("```", "").strip()[:2500]
    text = (
        "\n\n## 앞선 시도가 실패했다. 같은 실수를 되풀이하지 마라\n"
        f"```python\n{shown}\n```\n검사 실패({verdict.reason}):\n{verdict.detail[-1800:]}"
    )
    sources = "\n\n".join(work.test_source(test) for test in verdict.tests[:_SHOWN_TESTS])
    return f"{text}\n\n## 실패한 시험\n```python\n{sources[:3600]}\n```" if sources else text


def _fill_one(work: SlotWorkspace, model: ModelServer, name: str) -> SlotResult:
    before = work.check(with_stubs(work.rules()))
    if before.error:
        raise NotReady(f"{before.stage}: {before.error}")
    known = before.failures
    question = asked = _question(work, name)
    reasons: list[str] = []
    for tried in range(1, MAX_TRIES + 1):
        messages = [ChatMessage("system", SYSTEM), ChatMessage("user", asked)]
        answer = model.chat(messages, MAX_TOKENS).content
        try:
            body = answer_body(answer, work.rules(), name)
            verdict = _judge(work, name, body, known)
        except ValueError as exc:
            verdict = _Verdict("답 형식", str(exc))
        if verdict is None:
            work.save(fill(work.rules(), name, body))
            return SlotResult(name, True, tried, tuple(reasons))
        reasons.append(f"{verdict.reason}: {verdict.detail[-_KEPT_DETAIL:]}")
        asked = question + _again(work, answer, verdict)
    return SlotResult(name, False, MAX_TRIES, tuple(reasons))


def fill_slots(
    work: SlotWorkspace,
    model: ModelServer,
    only: Sequence[str] | None = None,
    progress: Progress | None = None,
) -> list[SlotResult]:
    """빈칸을 차례로 채운다. 못 채운 빈칸은 비워 둔다.

    모델 서버가 죽으면 ModelServerDown 이 그대로 올라가고, 그때까지 채운 것은 남는다.
    """
    results = []
    for name in empty_slots(work.rules()):
        if only is not None and name not in only:
            continue
        result = _fill_one(work, model, name)
        results.append(result)
        if progress is not None:
            progress(result)
    return results
