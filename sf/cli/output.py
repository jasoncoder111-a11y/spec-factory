"""공통 출력: 화면 판정 줄·--json sf.v1 봉투·실행 ID·실행 기록 (7-cli-spec §1·§6, NFR-15)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

Verdict = Literal["pass", "fail", "warn", "waiting"]
VERDICTS: tuple[Verdict, ...] = ("pass", "fail", "warn", "waiting")
_LABEL_TEXT = ("[통과]", "[실패]", "[주의]", "[대기]")
LABELS: dict[Verdict, str] = dict(zip(VERDICTS, _LABEL_TEXT, strict=True))
DETAIL_INDENT = " " * 7
MAX_FAILURES = 5


@dataclass(frozen=True)
class Item:
    """판정 줄 하나. detail 은 화면에서 들여 쓴 아래 줄로만 보인다.

    location 은 (파일, 줄 번호 또는 JSON 포인터), rule 은 규칙·검사 ID, ref 는 관련 ID (§6).
    """

    verdict: Verdict
    message: str
    detail: tuple[str, ...] = ()
    location: tuple[str, int | str | None] | None = None
    rule: str | None = None
    ref: str | None = None


@dataclass
class Report:
    """명령 한 번의 결과 (sf.v1 봉투와 같은 내용)."""

    command: str
    project: str
    run_id: str
    started_at: datetime
    items: list[Item] = field(default_factory=list)
    next: str | None = None
    exit_code: int = 0
    data: dict[str, Any] = field(default_factory=dict)


def verdict_of(report: Report) -> Verdict:
    """항목 중 가장 나쁜 판정: 실패 > 대기 > 주의 > 통과."""
    order: tuple[Verdict, ...] = ("fail", "waiting", "warn")
    return next((v for v in order if any(i.verdict == v for i in report.items)), "pass")


def _summary(report: Report) -> str:
    verdict = verdict_of(report)
    first = next((i for i in report.items if i.verdict == verdict), None)
    return first.message if first else ""


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _location(file: str, line: int | str | None) -> dict[str, Any]:
    """§6 location. JSON 포인터는 파일 뒤에 `#` 으로 붙인다 (line 은 정수만)."""
    if isinstance(line, int):
        return {"file": file, "line": line}
    return {"file": f"{file}#{line}" if line else file}


def _item(item: Item) -> dict[str, Any]:
    body: dict[str, Any] = {"verdict": item.verdict, "message": item.message}
    if item.location is not None:
        body["location"] = _location(*item.location)
    if item.rule is not None:
        body["rule"] = item.rule
    if item.ref is not None:
        body["ref"] = item.ref
    return body


def envelope(report: Report, ended_at: datetime) -> dict[str, Any]:
    """7-cli-schema.json 의 sf.v1 봉투."""
    return {
        "schema": "sf.v1",
        "command": report.command,
        "project": report.project,
        "run_id": report.run_id,
        "verdict": verdict_of(report),
        "exit_code": report.exit_code,
        "summary": _summary(report),
        "items": [_item(i) for i in report.items],
        "next": report.next,
        "data": report.data,
        "started_at": _iso(report.started_at),
        "ended_at": _iso(ended_at),
    }


def header(report: Report) -> str:
    """화면 첫 줄: 명령·프로젝트·실행 ID."""
    return f"sf {report.command} · {report.project} · {report.run_id}"


def omitted(count: int) -> str:
    """생략한 실패 수 줄 (--verbose 면 전부 보인다)."""
    return f"{DETAIL_INDENT}실패 {count}건 더 (--verbose)"


def render_text(report: Report, verbose: bool = False) -> str:
    """첫 줄 명령·프로젝트·실행 ID, 판정 줄, 마지막 줄 다음:. 실패는 기본 첫 5개만."""
    lines = [header(report), ""]
    failures = 0
    for item in report.items:
        if item.verdict == "fail":
            failures += 1
            if failures > MAX_FAILURES and not verbose:
                continue
        lines.append(f"{LABELS[item.verdict]} {item.message}")
        lines.extend(DETAIL_INDENT + d for d in item.detail)
    if failures > MAX_FAILURES and not verbose:
        lines.append(omitted(failures - MAX_FAILURES))
    lines.extend(["", f"다음: {report.next or '없음'}"])
    return "\n".join(lines)


def new_run_id(runs_dir: Path, today: date) -> str:
    """RUN-yyyymmdd-n. n 은 runs_dir 에 있는 같은 날 실행 폴더의 가장 큰 번호 + 1.

    동시에 시작한 다른 명령이 먼저 그 번호의 폴더를 만들었으면 다음 번호로 다시 한다.
    """
    prefix = f"RUN-{today:%Y%m%d}-"
    runs_dir.mkdir(parents=True, exist_ok=True)
    numbers = [p.name.removeprefix(prefix) for p in runs_dir.glob(prefix + "*")]
    n = 1 + max((int(s) for s in numbers if s.isdigit()), default=0)
    while True:
        try:
            (runs_dir / f"{prefix}{n}").mkdir()
        except FileExistsError:
            n += 1
        else:
            return f"{prefix}{n}"


def save_run(runs_dir: Path, report: Report, ended_at: datetime) -> Path:
    """전체 출력을 .sf/runs/<RUN-ID>/<명령>.json 에 남긴다 (7-cli-spec §1.2)."""
    path = runs_dir / report.run_id / f"{report.command.replace(' ', '-')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(envelope(report, ended_at), ensure_ascii=False, indent=2)
    path.write_text(body + "\n", encoding="utf-8")
    return path
