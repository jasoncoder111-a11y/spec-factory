"""업무 앱 하나를 찍고, 규칙 빈칸을 로컬 모델로 채우고, 도구로 확인한다 (T-35, sf stamp)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sf.production.ports import CheckOutcome, ModelRequestRejected, ModelServer, ModelServerDown
from sf.production.slot_fill import NotReady, SlotResult, SlotWorkspace, fill_slots
from sf.production.slot_review import SlotNote, review_slots
from sf.production.slot_text import empty_slots, owes, with_stubs


class StampRefused(Exception):
    """선행 조건이 모자라 찍지 않았다. next_step 은 사람이 할 일이다."""

    def __init__(self, reason: str, next_step: str) -> None:
        super().__init__(reason)
        self.next_step = next_step


class StampProject(Protocol):
    """앱을 찍을 프로젝트."""

    def stamp(self) -> int:
        """앱을 찍고 파일 수를 돌려준다. 할 수 없으면 StampRefused."""
        ...

    def slots(self) -> SlotWorkspace: ...

    def verify(self, out_dir: Path) -> tuple[CheckOutcome, ...]: ...


@dataclass(frozen=True)
class StampOutcome:
    """untested 는 합격 시험이 없어 맡기지 않은 빈칸, stopped 는 모델이 멈춘 까닭.

    review 는 지금까지 채운 빈칸 모두(앞선 실행에서 채운 것 포함)의 검토 결과다.
    """

    files: int
    results: tuple[SlotResult, ...]
    untested: tuple[str, ...]
    left: tuple[str, ...]
    stopped: str | None
    checks: tuple[CheckOutcome, ...]
    review: tuple[SlotNote, ...] = ()


def _untested(work: SlotWorkspace, names: list[str]) -> tuple[str, ...]:
    """임시 본문으로도 떨어지는 시험이 없는 빈칸. 채워도 맞는지 가릴 수 없다."""
    rules = work.rules()
    report = work.check(with_stubs(rules))
    if report.error:
        raise NotReady(f"{report.stage}: {report.error}")
    failed = report.failures.items()
    return tuple(n for n in names if not any(owes(rules, n, test, out) for test, out in failed))


def stamp_system(
    project: StampProject,
    model: ModelServer | None,
    out_dir: Path,
    progress: Callable[[SlotResult], None] | None = None,
) -> StampOutcome:
    """model 이 None 이면 찍기만 한다. 빈칸이 남으면 확인 검사는 돌리지 않는다."""
    files = project.stamp()
    work = project.slots()
    results: list[SlotResult] = []

    def keep(result: SlotResult) -> None:
        results.append(result)
        if progress is not None:
            progress(result)

    names = empty_slots(work.rules())
    untested: tuple[str, ...] = ()
    stopped = None
    if names and model is not None:
        untested = _untested(work, names)
        try:
            fill_slots(work, model, [name for name in names if name not in untested], keep)
        except (ModelServerDown, ModelRequestRejected) as exc:
            stopped = str(exc)
    left = tuple(empty_slots(work.rules()))
    checks = () if left else project.verify(out_dir)
    review = review_slots(work.rules(), work.models())
    return StampOutcome(files, tuple(results), untested, left, stopped, checks, review)
