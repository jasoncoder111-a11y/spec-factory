"""sf review: 문서 평가 조립과 출력 (T-11, F-03, AC-03.1~03.3, BR-06, WF-F03, 7-cli-spec §3).

설정은 sf.toml `[models]` → 환경 변수 SF_REVIEW_MODEL·SF_REVIEW_URL → `--model` 순으로 덮는다.
기본값은 docs/env.md 의 맥북 구성(작성 qwen3.6-35b-a3b, 평가 gpt-oss-20b, llama.cpp 8082)이다.
"""

from __future__ import annotations

import os
import sqlite3
import tomllib
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sf.adapters.store import SqliteSpecRepository
from sf.cli.check import DOCS_DIR, EXIT_FAIL, _read_docs
from sf.cli.output import LABELS, Item, Report, header
from sf.cli.project import CONFIG_FILE, Project, usage_error
from sf.spec.domain import DOCUMENT_FILES, SpecVersionConflict
from sf.spec.ports import ReviewModel, ReviewModelUnavailable
from sf.spec.review import (
    REVIEW_CRITERIA,
    DocumentReview,
    ReviewResponseInvalid,
    SameModelFamily,
)
from sf.spec.services import ReviewRequest, ReviewResult, review_document

DEFAULT_AUTHOR = "qwen3.6-35b-a3b"
DEFAULT_REVIEWER = "gpt-oss-20b"
DEFAULT_SERVER = "llama.cpp"
DEFAULT_URL = "http://127.0.0.1:8082"
_LABEL_WIDTH = 14


@dataclass(frozen=True)
class ReviewModelConfig:
    """평가 모델 조립 값: 모델 이름, 서버 종류(llama.cpp·ollama·mlx), 서버 주소."""

    name: str
    server: str
    url: str


@dataclass(frozen=True)
class ReviewOptions:
    """sf review 인자: 문서 종류, --model, 평가 모델 조립 함수, 시계."""

    kind: str
    model: str | None
    make_model: Callable[[ReviewModelConfig], ReviewModel]
    clock: Callable[[], datetime]


def _models_section(project: Project) -> Mapping[str, Any]:
    data = tomllib.loads((project.root / CONFIG_FILE).read_text(encoding="utf-8"))
    section = data.get("models", {})
    return section if isinstance(section, dict) else {}


def review_config(project: Project, model_option: str | None) -> tuple[str, ReviewModelConfig]:
    """(작성 모델, 평가 모델 조립 값). sf.toml → SF_* → --model 순으로 덮는다."""
    models = _models_section(project)
    author = str(models.get("author", DEFAULT_AUTHOR))
    name = model_option or os.environ.get("SF_REVIEW_MODEL") or models.get("review")
    url = os.environ.get("SF_REVIEW_URL") or models.get("review_url")
    config = ReviewModelConfig(
        str(name or DEFAULT_REVIEWER),
        str(models.get("review_server", DEFAULT_SERVER)),
        str(url or DEFAULT_URL),
    )
    return author, config


def run_review(
    report: Report, project: Project, conn: sqlite3.Connection, options: ReviewOptions
) -> None:
    """문서 하나를 평가하고 보고서를 docs/reviews/ 에 쓴다. 종료 코드는 7-cli-spec §3."""
    filename = DOCUMENT_FILES[options.kind]
    files = _read_docs(project)
    if filename not in files:
        usage_error(
            report, f"문서가 없습니다: {DOCS_DIR}/{filename}", "sf new 로 만든 폴더에서 실행"
        )
        return
    author, config = review_config(project, options.model)
    try:
        model = options.make_model(config)
    except ValueError as exc:
        usage_error(
            report, f"평가 모델 설정 오류: {exc}", f"{CONFIG_FILE} 의 [models] 를 고친 뒤 실행"
        )
        return
    request = ReviewRequest(project.name, str(project.root), filename, files, author)
    try:
        result = review_document(SqliteSpecRepository(conn), model, request, options.clock)
    except (
        SameModelFamily,
        ReviewModelUnavailable,
        SpecVersionConflict,
        ReviewResponseInvalid,
    ) as exc:
        _failed(report, exc, options.kind, config.url)
        return
    if result.review is None:
        _blocked(report, result, options.kind)
        return
    (project.root / result.report_path).parent.mkdir(parents=True, exist_ok=True)
    (project.root / result.report_path).write_text(result.report_text, encoding="utf-8")
    _reviewed(report, result, result.review, (model.name, author), options.kind)


def _failed(report: Report, exc: Exception, kind: str, url: str) -> None:
    again = f"sf review {kind}"
    if isinstance(exc, ReviewResponseInvalid):
        report.items.append(Item("fail", f"평가 모델의 답을 읽을 수 없습니다: {exc}"))
        report.exit_code = EXIT_FAIL
        report.next = f"다시 {again}"
    elif isinstance(exc, ReviewModelUnavailable):
        usage_error(
            report,
            f"평가 모델 서버에 연결할 수 없습니다: {url} ({exc})",
            f"리뷰 모델 서버를 띄운 뒤 다시 {again} (docs/env.md §7)",
        )
    elif isinstance(exc, SpecVersionConflict):
        message = (
            f"{DOCUMENT_FILES[kind]} {exc.version}: 같은 버전인데 내용이 다릅니다. 버전을 올리세요"
        )
        usage_error(report, message, f"문서 머리 표의 버전을 올린 뒤 {again}")
    else:
        usage_error(report, str(exc), f"다른 계열의 모델로 {again} --model <이름>")


def _blocked(report: Report, result: ReviewResult, kind: str) -> None:
    """점검 위반이 있는 문서는 평가하지 않는다 (7-cli-spec §3, 종료 1)."""
    report.items.append(
        Item("fail", f"명세 점검 위반 {len(result.blockers)}건 — 평가하지 않았습니다")
    )
    report.items.extend(
        Item(
            "fail",
            f"{v.file}:{v.line}  {v.rule} {v.message}"
            if v.line is not None
            else f"{v.file}  {v.rule} {v.message}",
            location=(v.file, v.line),
            rule=v.rule,
            ref=v.ref,
        )
        for v in result.blockers
    )
    report.data = {"document": result.filename, "version": result.version}
    report.exit_code = EXIT_FAIL
    report.next = f"위반을 고친 뒤 다시 sf review {kind}"


def _reviewed(
    report: Report,
    result: ReviewResult,
    review: DocumentReview,
    models: tuple[str, str],
    kind: str,
) -> None:
    for key, label in REVIEW_CRITERIA.items():
        report.items.append(Item("pass", f"{label} {review.scores[key]}점", rule=key))
    report.data = {
        "document": result.filename,
        "version": result.version,
        "reviewer_model": models[0],
        "author_model": models[1],
        "scores": review.scores,
        "findings": [
            {"criterion": f.criterion, "location": f.location, "problem": f.problem, "fix": f.fix}
            for f in review.findings
        ],
        "report_path": result.report_path,
    }
    report.next = f"고친 뒤 다시 sf review {kind} 또는 승인 sf approve {kind}"


def _pad(text: str, width: int) -> str:
    """화면 폭 기준으로 채운다 (한글은 두 칸)."""
    used = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    return text + " " * max(width - used, 1)


def _score_lines(data: Mapping[str, Any]) -> list[str]:
    counts: dict[str, int] = {}
    for finding in data["findings"]:
        counts[finding["criterion"]] = counts.get(finding["criterion"], 0) + 1
    lines = [_pad("기준", _LABEL_WIDTH) + "점수(5점)"]
    for key, label in REVIEW_CRITERIA.items():
        line = f"{_pad(label, _LABEL_WIDTH)}{data['scores'][key]}"
        if counts.get(key):
            line += f"   ← 지적 {counts[key]}건"
        lines.append(line)
    return lines


def render_review(report: Report, verbose: bool = False) -> str:
    """WF-F03: 평가 모델·작성 모델, 기준별 점수, 지적(위치·문제 → 고칠 방향), 저장 위치, 다음."""
    data = report.data
    if "scores" not in data:
        lines = [header(report), ""]
        lines.extend(f"{LABELS[i.verdict]} {i.message}" for i in report.items)
        return "\n".join([*lines, "", f"다음: {report.next or '없음'}"])
    lines = [
        header(report),
        f"평가 모델 {data['reviewer_model']} (작성: {data['author_model']})"
        f" · {data['document']} {data['version']}",
        "",
        *_score_lines(data),
        "",
        "지적",
        *(
            f" {n}. {f['location']} {f['problem']} → {f['fix']}"
            for n, f in enumerate(data["findings"], start=1)
        ),
    ]
    if not data["findings"]:
        lines.append(" 없음")
    lines.extend(["", f"저장: {data['report_path']}", f"다음: {report.next}"])
    return "\n".join(lines)
