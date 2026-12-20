"""백엔드 마감 관문 규칙 (T-19, F-07, PRD §7.2, AC-09.7, NFR-08, BR-28, 7-cli-spec §4).

검사 판정, 검토 모델 의견(SOLID·OWASP) 읽기, 화면 개발 통합 가이드 내용을 만드는 순수 함수만 둔다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

# PRD §7.2: 1 전체 API 테스트, 5 구조 규칙, 7·8 보안, 10 라이선스, 12 문서 동기화, 14 엑셀 왕복.
BACKEND_CHECKS = (1, 5, 7, 8, 10, 12, 14)
CHECK_LICENSES = 10
EXIT_PASS, EXIT_FAIL, EXIT_LICENSE_UNKNOWN = 0, 1, 2
REVIEW_AREAS = ("SOLID", "보안")
GUIDE_PATH = "docs/frontend-integration.md"
COMMON_APP = "backend/apps/core/"  # 템플릿이 만드는 공통 앱 (T-16)
_METHODS = ("get", "post", "put", "patch", "delete")
_NOTE_RE = re.compile(r"^\s*[-*]\s*\[(?P<area>SOLID|보안)\]\s*(?P<body>.+?)\s*$")
_LOCATION_RE = re.compile(r"^(?P<loc>[\w./-]+\.py(?::\d+)?)\s*[:—–-]\s*(?P<text>.+)$")

Verdict = Literal["pass", "fail", "warn"]


@dataclass(frozen=True)
class GateCheck:
    """검사 하나의 결과 (ERD check_result). output_path 는 원본 출력 파일."""

    check_no: int
    name: str
    tool: str
    tool_version: str
    verdict: Verdict
    metric: str | None
    output_path: str


@dataclass(frozen=True)
class BackendChecks:
    """마감 관문 검사 결과와 라이선스 판정 내역 (종료 코드 2 를 가르는 데 쓴다)."""

    checks: tuple[GateCheck, ...]
    forbidden_licenses: tuple[str, ...] = ()
    unknown_licenses: tuple[str, ...] = ()

    @property
    def failed(self) -> tuple[GateCheck, ...]:
        return tuple(c for c in self.checks if c.verdict == "fail")


@dataclass(frozen=True)
class ReviewNote:
    """검토 모델 의견 한 줄. 판정이 아니라 backend 수동 확인 항목이 된다 (AC-09.7)."""

    area: str
    location: str | None
    text: str

    @property
    def item_text(self) -> str:
        """확인 목록에 들어갈 문장."""
        where = f"{self.location}: " if self.location else ""
        return f"[검토 의견·{self.area}] {where}{self.text}"


@dataclass(frozen=True)
class SkippedFile:
    """검토 모델의 의견을 받지 못한 파일과 까닭."""

    path: str
    reason: str


def backend_exit(result: BackendChecks) -> tuple[Literal["pass", "fail"], int]:
    """판정과 종료 코드: 0 통과, 1 실패, 2 라이선스 불명만 남음 (7-cli-spec §4, BR-28)."""
    failed = {c.check_no for c in result.failed}
    if not failed:
        return "pass", EXIT_PASS
    only_unknown = failed == {CHECK_LICENSES} and not result.forbidden_licenses
    if only_unknown and result.unknown_licenses:
        return "fail", EXIT_LICENSE_UNKNOWN
    return "fail", EXIT_FAIL


def split_sources(
    sources: Mapping[str, str], budget: int, batch_size: int
) -> tuple[tuple[dict[str, str], ...], tuple[str, ...]]:
    """코드를 파일 단위 묶음으로 나눈다. (묶음들, 전체 상한 budget 때문에 빠진 파일).

    크기는 코드 글자 수. batch_size 보다 큰 파일은 자르지 않고 혼자 한 묶음이 된다.
    공장이 만든 공통 앱은 프로젝트마다 같으므로 뒤로 미뤄, 상한에 걸려도 업무 코드는 본다.
    """
    batches: list[dict[str, str]] = []
    over: list[str] = []
    total = size = 0
    for path in sorted(sources, key=lambda p: (COMMON_APP in p, p)):
        text = sources[path]
        if total + len(text) > budget:
            over.append(path)
            continue
        if not batches or size + len(text) > batch_size:
            batches.append({})
            size = 0
        batches[-1][path] = text
        size += len(text)
        total += len(text)
    return tuple(batches), tuple(over)


def review_prompt(sources: Mapping[str, str]) -> str:
    """검토 모델에 보낼 질문 (묶음 하나)."""
    parts = [f"=== {path}\n{text}" for path, text in sources.items()]
    head = (
        "너는 Django 백엔드 코드 검토자다. 아래 코드를 읽고 SOLID 원칙(단일 책임, 개방-폐쇄, "
        "리스코프 치환, 인터페이스 분리, 의존성 역전)과 OWASP Top 10 보안 관점의 문제만 적어라.\n"
        "규칙: 뷰·API·모델에 업무 규칙이 있으면 지적한다. 서비스가 외부 요소(파일·시간·네트워크)를 "
        "직접 만들어 테스트에서 바꿀 수 없으면 지적한다. 확실하지 않은 것은 적지 않는다. "
        "아래 코드는 전체의 일부일 수 있으니, 보이지 않는 파일이 없다고 지적하지 않는다.\n"
        "형식: 한 줄에 의견 하나, 한국어로. `- [SOLID] 파일경로:줄 — 의견` 또는 "
        "`- [보안] 파일경로:줄 — 의견`. 문제가 없으면 `없음` 한 단어만 쓴다.\n\n"
    )
    return head + "\n\n".join(parts)


def parse_review_notes(answer: str) -> tuple[ReviewNote, ...]:
    """모델 답에서 `- [SOLID|보안] 위치 — 의견` 줄만 읽는다. 형식이 다른 줄은 버린다."""
    notes: list[ReviewNote] = []
    seen: set[tuple[str, str]] = set()
    for line in answer.splitlines():
        match = _NOTE_RE.match(line)
        if match is None:
            continue
        body = match["body"].strip("` ")
        located = _LOCATION_RE.match(body)
        location = located["loc"] if located else None
        text = (located["text"] if located else body).strip()
        if text and (match["area"], body) not in seen:
            seen.add((match["area"], body))
            notes.append(ReviewNote(match["area"], location, text))
    return tuple(notes)


def render_review(notes: Iterable[ReviewNote], model: str, commit: str,
                  files: Iterable[str], skipped: Sequence[SkippedFile]) -> str:  # fmt: skip
    """검토 의견 기록 (판정에 넣지 않음, AC-09.7). skipped 가 있으면 일부만 검토한 것이다."""
    lines = [
        f"# backend 검토 의견 ({commit[:12]})",
        "",
        f"검토 모델: {model}. 판정에 넣지 않고 `sf approve backend` 확인 목록에 들어간다(AC-09.7).",
        "",
    ]
    if skipped:
        lines += [f"**일부만 검토했다.** 검토하지 않은 파일 {len(skipped)}개는 맨 아래에 있다.", ""]
    items = [f"- {n.item_text}" for n in notes]
    nothing = "- 읽은 파일에서는 없음" if skipped else "- 없음"
    lines += ["## 의견", "", *(items or [nothing])]
    lines += ["", "## 읽은 파일", "", *(f"- `{f}`" for f in files)]
    if skipped:
        lines += ["", "## 검토하지 않은 파일", "", *(f"- `{s.path}` — {s.reason}" for s in skipped)]
    return "\n".join(lines) + "\n"


def _operations(openapi: Mapping[str, Any]) -> list[tuple[str, str, Mapping[str, Any]]]:
    paths = openapi.get("paths")
    if not isinstance(paths, Mapping):
        return []
    found: list[tuple[str, str, Mapping[str, Any]]] = []
    for path in sorted(paths):
        item = paths[path]
        if not isinstance(item, Mapping):
            continue
        for method in _METHODS:
            op = item.get(method)
            if isinstance(op, Mapping):
                found.append((method.upper(), str(path), op))
    return found


def _cell(text: object) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip() or "-"


def render_integration_guide(project: str, openapi: Mapping[str, Any], commit: str) -> str:
    """화면 개발용 통합 가이드 (F-13). 구현에서 다시 뽑은 OpenAPI 로 만든다."""
    rows = [
        f"| {method} | `{path}` | {_cell(op.get('operationId'))} | "
        f"{_cell(op.get('summary') or op.get('description'))} |"
        for method, path, op in _operations(openapi)
    ]
    lines = [
        f"# {project} 화면 개발 통합 가이드",
        "",
        f"`sf gate backend`가 마감 관문을 통과한 커밋 `{commit[:12]}`에서 만들었다(F-13). "
        "API 원본은 `docs/7-swagger.json`이고, 이 표는 구현에서 다시 뽑은 OpenAPI와 같다(검사 12).",
        "",
        "## 공통 규칙",
        "",
        "- 서버는 `http://127.0.0.1:8000`에서만 연다. 화면은 외부 주소(CDN·글꼴·스크립트)를 쓰지 "
        "않는다(BR-24).",
        "- 화면은 Django 템플릿 + htmx로 만들고, 업무 규칙은 API와 같은 services 함수를 쓴다"
        "(아키텍처 §3.1).",
        "- 상태를 바꾸는 요청(POST·PUT·PATCH·DELETE)은 CSRF 토큰을 보낸다(`X-CSRFToken` 헤더).",
        "- 오류 응답은 `{code, message, br_id, fields}` 형식이다. "
        "`br_id`가 있으면 화면 문구에 함께 보여 준다(7-cli-spec §7).",
        "",
        "## API 목록",
        "",
        "| 메서드 | 경로 | operationId | 설명 |",
        "| --- | --- | --- | --- |",
        *(rows or ["| - | - | - | API 없음 |"]),
    ]
    return "\n".join(lines) + "\n"
