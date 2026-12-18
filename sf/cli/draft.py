"""sf draft <문서>: 문서 초안 보조 조립과 출력 (T-31, F-02, AC-02.1~02.3, BR-03, 7-cli-spec §3).

메모는 `--notes <파일>`, 없으면 프로젝트 `notes/*.md` 를 모두 읽는다 (SC-01.2).
작성 모델 설정은 sf.toml `[models]` author·author_server·author_url → SF_AUTHOR_URL 순으로 덮는다.
기본 주소는 docs/env.md 의 주 모델 포트 8081 이다.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sf.adapters.store import SqliteSpecRepository
from sf.cli.check import EXIT_FAIL, _read_docs
from sf.cli.output import Item, Report
from sf.cli.project import CONFIG_FILE, Project, usage_error
from sf.cli.review import DEFAULT_AUTHOR, DEFAULT_SERVER, ReviewModelConfig, _models_section
from sf.spec.domain import DOCUMENT_FILES, SpecVersionConflict
from sf.spec.draft import DraftResponseInvalid
from sf.spec.ports import ReviewModel, ReviewModelUnavailable
from sf.spec.services import (
    DraftNeedsApproval,
    DraftNotesMissing,
    DraftRequest,
    DraftResult,
    draft_document,
)

DEFAULT_AUTHOR_URL = "http://127.0.0.1:8081"
NOTES_DIR = "notes"


@dataclass(frozen=True)
class DraftOptions:
    """sf draft 인자: 문서 종류, --notes, 작성 모델 조립 함수, 시계, 템플릿 폴더."""

    kind: str
    notes: str | None
    make_model: Callable[[ReviewModelConfig], ReviewModel]
    clock: Callable[[], datetime]
    template_root: Path


def author_config(project: Project) -> ReviewModelConfig:
    """작성 모델 조립 값. sf.toml → SF_AUTHOR_URL 순으로 덮는다."""
    models = _models_section(project)
    url = os.environ.get("SF_AUTHOR_URL") or models.get("author_url")
    return ReviewModelConfig(
        str(models.get("author", DEFAULT_AUTHOR)),
        str(models.get("author_server", DEFAULT_SERVER)),
        str(url or DEFAULT_AUTHOR_URL),
    )


def _read_notes(project: Project, option: str | None) -> str | None:
    """메모 내용. --notes 파일이 없으면 None."""
    if option is not None:
        path = Path(option)
        return path.read_text(encoding="utf-8") if path.is_file() else None
    files = sorted((project.root / NOTES_DIR).glob("*.md"))
    return "\n\n".join(
        f"--- {NOTES_DIR}/{p.name} ---\n{p.read_text(encoding='utf-8')}" for p in files
    )


def run_draft(
    report: Report, project: Project, conn: sqlite3.Connection, options: DraftOptions
) -> None:
    """초안과 질문 목록을 docs/ 에 쓴다. 종료 코드는 7-cli-spec §3 (0 작성, 3 앞 단계 미승인)."""
    again = f"sf draft {options.kind}"
    notes = _read_notes(project, options.notes)
    if notes is None:
        usage_error(
            report, f"메모 파일이 없습니다: {options.notes}", f"메모 파일을 확인한 뒤 {again}"
        )
        return
    filename = DOCUMENT_FILES[options.kind]
    template = (options.template_root / "docs" / filename).read_text(encoding="utf-8")
    config = author_config(project)
    try:
        model = options.make_model(config)
    except ValueError as exc:
        usage_error(
            report, f"작성 모델 설정 오류: {exc}", f"{CONFIG_FILE} 의 [models] 를 고친 뒤 {again}"
        )
        return
    request = DraftRequest(
        project.name,
        str(project.root),
        options.kind,
        _read_docs(project),
        template.replace("{{project}}", project.name),
        notes,
    )
    try:
        result = draft_document(SqliteSpecRepository(conn), model, request, options.clock)
    except (
        DraftNeedsApproval,
        DraftNotesMissing,
        ReviewModelUnavailable,
        SpecVersionConflict,
        DraftResponseInvalid,
        ValueError,
    ) as exc:
        _failed(report, exc, again, config.url)
        return
    for path, text in (
        (f"docs/{filename}", result.text),
        (result.questions_path, result.questions_text),
    ):
        (project.root / path).parent.mkdir(parents=True, exist_ok=True)
        (project.root / path).write_text(text, encoding="utf-8")
    _drafted(report, result, options.kind)


def _failed(report: Report, exc: Exception, again: str, url: str) -> None:
    if isinstance(exc, DraftResponseInvalid):
        report.items.append(Item("fail", f"작성 모델의 답을 쓸 수 없습니다: {exc}"))
        report.exit_code = EXIT_FAIL
        report.next = f"다시 {again}"
    elif isinstance(exc, DraftNeedsApproval):
        usage_error(report, f"{exc}. 먼저 승인하세요", f"sf approve {exc.kinds[0]}")
    elif isinstance(exc, DraftNotesMissing):
        usage_error(
            report,
            f"메모가 없습니다: {NOTES_DIR}/ 에 메모(.md)를 넣거나 --notes <파일>을 주세요",
            f"{NOTES_DIR}/ 에 메모를 넣고 {again}",
        )
    elif isinstance(exc, ReviewModelUnavailable):
        usage_error(
            report,
            f"작성 모델 서버에 연결할 수 없습니다: {url} ({exc})",
            f"주 모델 서버를 띄운 뒤 다시 {again} (docs/env.md)",
        )
    else:
        usage_error(report, str(exc), f"문서 머리 표의 버전을 확인한 뒤 {again}")


def _drafted(report: Report, result: DraftResult, kind: str) -> None:
    report.items.append(Item("pass", f"초안 작성: docs/{result.filename} {result.version}"))
    report.items.extend(
        Item(
            "warn",
            f"docs/{v.file}:{v.line}  {v.rule} {v.message}"
            if v.line is not None
            else f"docs/{v.file}  {v.rule} {v.message}",
            location=(f"docs/{v.file}", v.line),
            rule=v.rule,
            ref=v.ref,
        )
        for v in result.warnings
    )
    report.items.extend(
        Item("waiting", f"질문 {n}. [{q.topic}] {q.question}")
        for n, q in enumerate(result.questions, start=1)
    )
    report.data = {
        "document": result.filename,
        "version": result.version,
        "questions": [{"topic": q.topic, "question": q.question} for q in result.questions],
        "questions_path": result.questions_path,
    }
    if result.questions:
        answer = f"{result.questions_path} 의 답을 메모에 더해 다시 sf draft {kind}"
        report.next = f"{answer}, 또는 sf review {kind}"
    elif result.warnings:
        report.next = f"주의를 고친 뒤 sf review {kind}"
    else:
        report.next = f"sf review {kind}"
