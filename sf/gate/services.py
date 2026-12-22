"""검증 컨텍스트 유스케이스 (아키텍처 §3.2).

T-18: 문서-코드 동기화 검사 (F-08, AC-08.1~08.3, ERD §7, PRD §7.2 검사 11·12, BR-22).
T-19: 백엔드 마감 관문 (F-07, PRD §7.2, AC-09.7, BR-28).
T-23: E2E 관문 (F-07, F-09, PRD §7.2 검사 15 실행·16, AC-04.1, BR-11, BR-16).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from sf.gate.backend import (
    GUIDE_PATH,
    BackendChecks,
    GateCheck,
    ReviewNote,
    SkippedFile,
    backend_exit,
    parse_review_notes,
    render_integration_guide,
    render_review,
    review_prompt,
    split_sources,
)
from sf.gate.domain import (
    CHECK_DOC_SYNC,
    DocSyncReport,
    SyncFinding,
    check_ent_trace,
    compare_erd_tables,
    compare_openapi,
    compare_schema,
    parse_schema_sql,
)
from sf.gate.e2e import ScenarioResult, judge_e2e, scenario_ids, scenario_tests
from sf.gate.ports import (
    BackendInspector,
    BackendProject,
    E2EProject,
    GateRepository,
    Reviewer,
    ReviewerUnavailable,
)

SWAGGER_DOC = "7-swagger.json"
SCHEMA_DOC = "schema.sql"
ERD_DOC = "6-erd.md"
REVIEW_JSON = "review.json"  # sf approve backend 가 확인 항목으로 읽는다 (AC-09.7)


def _missing(name: str) -> SyncFinding:
    return SyncFinding(check_no=CHECK_DOC_SYNC, target=name, problem="문서가 없음")


def _check_openapi(backend: BackendInspector, text: str) -> list[SyncFinding]:
    try:
        documented = json.loads(text)
    except json.JSONDecodeError as error:
        return [SyncFinding(CHECK_DOC_SYNC, SWAGGER_DOC, f"JSON 을 읽을 수 없음: {error.msg}")]
    if not isinstance(documented, dict):
        return [SyncFinding(CHECK_DOC_SYNC, SWAGGER_DOC, "JSON 최상위가 객체가 아님")]
    return compare_openapi(documented, backend.openapi())


# 이슈 관문에서는 아직 만들지 않은 항목(문서에만 있음)을 넘긴다. 마감 관문은 모두 본다.
NOT_YET_BUILT = frozenset({"구현에 없는 엔드포인트", "마이그레이션 결과에 없음"})


def check_doc_sync(
    backend: BackendInspector,
    docs: Mapping[str, str],
    spec_ent_ids: set[str],
    partial: bool = False,
) -> DocSyncReport:
    """문서 셋(스웨거·schema.sql·ERD)과 구현, 명세 ENT 를 대조한다 (T-18, F-08, BR-22).

    docs 는 문서 이름(7-swagger.json·schema.sql·6-erd.md) → 내용. 없는 문서는 그 이름의 finding.
    ERD 는 core 를 포함한 모든 apps 모델의 db_table 을 대조한다 (ERD §7).
    partial 이면(이슈 관문) 문서에만 있고 아직 구현하지 않은 엔드포인트·테이블은 넘긴다.
    구현에 있는데 문서와 다르거나 문서에 없는 것은 그대로 실패다 (T-21에서 확인: 첫 이슈는
    API 가 없어 차이 0 을 맞출 수 없음). 백엔드 마감 관문은 partial=False 로 차이 0 을 본다.
    """
    findings: list[SyncFinding] = []
    swagger = docs.get(SWAGGER_DOC)
    if swagger is None:
        findings.append(_missing(SWAGGER_DOC))
    else:
        findings += _check_openapi(backend, swagger)
    schema = docs.get(SCHEMA_DOC)
    if schema is None:
        findings.append(_missing(SCHEMA_DOC))
    else:
        findings += compare_schema(parse_schema_sql(schema), backend.schema())
    erd = docs.get(ERD_DOC)
    if erd is None:
        findings.append(_missing(ERD_DOC))
    else:
        findings += compare_erd_tables(erd, [m.db_table for m in backend.models()])
    findings += check_ent_trace(backend.models(), spec_ent_ids)
    if partial:
        findings = [f for f in findings if f.problem not in NOT_YET_BUILT]
    return DocSyncReport(findings=tuple(findings))


# ---------------------------------------------------------------- T-19 백엔드 마감 관문

REVIEW_BUDGET = 60_000  # 관문 한 번에 검토하는 코드 글자 수 상한 (모든 묶음 합계)
REVIEW_BATCH_SIZE = 15_000  # 질문 하나에 넣는 코드 글자 수. 실제 모델로 재서 조정한다
REVIEW_MAX_TOKENS = 8192  # gpt-oss 는 생각 과정이 먼저 나와 넉넉히 준다 (T-11 과 같음)
EMPTY_ANSWER = "검토 모델이 빈 답을 냈습니다 (출력 상한 안에 끝내지 못함)"
OVER_BUDGET = f"전체 검토 상한 {REVIEW_BUDGET:,}자를 넘어 묻지 않음"


@dataclass(frozen=True)
class BackendGatePorts:
    repo: GateRepository
    project: BackendProject
    reviewer: Reviewer | None  # None 이면 검토 의견 생략 (--skip-review)


@dataclass(frozen=True)
class BackendGateRequest:
    project_name: str
    run_key: str
    device: str
    out_dir: Path  # .sf/runs/<RUN-ID>/backend


@dataclass(frozen=True)
class BackendGateOutcome:
    commit: str
    result: BackendChecks
    verdict: str
    exit_code: int
    notes: tuple[ReviewNote, ...]
    review_path: str | None
    review_error: str | None
    review_skipped: tuple[SkippedFile, ...]  # 의견이 있어도 이것이 있으면 일부만 검토한 것
    guide_path: str | None


@dataclass(frozen=True)
class _Review:
    notes: tuple[ReviewNote, ...] = ()
    path: str | None = None
    error: str | None = None
    skipped: tuple[SkippedFile, ...] = ()


def _ask_batches(
    reviewer: Reviewer, batches: Sequence[Mapping[str, str]], out_dir: Path
) -> tuple[list[ReviewNote], list[SkippedFile]]:
    """묶음을 차례로 묻는다. 빈 답은 그 묶음만 빼고, 서버 연결 실패면 남은 묶음을 묻지 않는다."""
    notes: list[ReviewNote] = []
    failed: list[SkippedFile] = []
    for index, batch in enumerate(batches):
        prompt = review_prompt(batch)
        (out_dir / f"review-prompt-{index + 1:02d}.md").write_text(prompt, encoding="utf-8")
        try:
            answer = reviewer.ask(prompt, REVIEW_MAX_TOKENS)
        except ReviewerUnavailable as exc:
            failed += [SkippedFile(path, str(exc)) for rest in batches[index:] for path in rest]
            break
        (out_dir / f"review-answer-{index + 1:02d}.md").write_text(answer, encoding="utf-8")
        if answer.strip():
            notes += parse_review_notes(answer)
        else:
            failed += [SkippedFile(path, EMPTY_ANSWER) for path in batch]
    return notes, failed


def _review(ports: BackendGatePorts, out_dir: Path, commit: str) -> _Review:
    """검토 모델 의견을 받아 기록한다. 판정과 무관하다 (AC-09.7)."""
    reviewer = ports.reviewer
    if reviewer is None:
        return _Review()
    batches, over = split_sources(ports.project.sources(), REVIEW_BUDGET, REVIEW_BATCH_SIZE)
    out_dir.mkdir(parents=True, exist_ok=True)
    found, failed = _ask_batches(reviewer, batches, out_dir)
    skipped = (*failed, *(SkippedFile(path, OVER_BUDGET) for path in over))
    missed = {s.path for s in skipped}
    files = [path for batch in batches for path in batch if path not in missed]
    if not files:
        reasons = dict.fromkeys(s.reason for s in failed or skipped)
        return _Review(error=" / ".join(reasons) or "검토할 코드가 없습니다", skipped=skipped)
    notes = tuple(dict.fromkeys(found))  # 묶음이 달라도 같은 의견은 한 번만
    data = {
        "commit": commit,
        "model": reviewer.name,
        "partial": bool(skipped),
        "skipped": [asdict(s) for s in skipped],
        "notes": [asdict(n) for n in notes],
    }
    (out_dir / REVIEW_JSON).write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    review = out_dir / "review.md"
    text = render_review(notes, reviewer.name, commit, files, skipped)
    review.write_text(text, encoding="utf-8")
    return _Review(notes, str(review), None, skipped)


def run_backend_gate(
    ports: BackendGatePorts, request: BackendGateRequest, clock: Callable[[], datetime]
) -> BackendGateOutcome:
    """백엔드 마감 관문 (T-19, F-07, PRD §7.2). 통과하면 통합 가이드를 만든다 (F-13)."""
    commit = ports.project.head()
    started = clock().isoformat()
    with ports.repo.transaction():
        run_id = ports.repo.start_gate_run(request.run_key, request.device, commit, started)
    result = ports.project.check(request.out_dir)
    verdict, exit_code = backend_exit(result)
    with ports.repo.transaction():
        ports.repo.add_backend_gate(run_id, commit, result, clock().isoformat())
    review = _review(ports, request.out_dir, commit)
    guide = None
    if verdict == "pass":
        text = render_integration_guide(request.project_name, ports.project.openapi(), commit)
        guide = ports.project.write(GUIDE_PATH, text)
    with ports.repo.transaction():
        ports.repo.finish_run(run_id, clock().isoformat(), verdict)
    return BackendGateOutcome(commit, result, verdict, exit_code, review.notes, review.path,
                              review.error, review.skipped, guide)  # fmt: skip


# ---------------------------------------------------------------- T-23 E2E 관문

EXIT_PROBLEMS = 3


@dataclass(frozen=True)
class E2EGatePorts:
    repo: GateRepository
    project: E2EProject


@dataclass(frozen=True)
class E2EGateRequest:
    project_name: str
    run_key: str
    device: str
    out_dir: Path  # .sf/runs/<RUN-ID>/e2e


@dataclass(frozen=True)
class E2EGateOutcome:
    commit: str
    checks: tuple[GateCheck, ...]
    verdict: str
    exit_code: int
    scenarios: tuple[ScenarioResult, ...]
    screenshots: tuple[str, ...]
    blocked: tuple[str, ...]
    problems: tuple[str, ...]


def run_e2e_gate(
    ports: E2EGatePorts, request: E2EGateRequest, clock: Callable[[], datetime]
) -> E2EGateOutcome:
    """E2E 관문 (T-23). 선행 조건이 없으면 기록 없이 종료 3, 아니면 판정을 커밋에 묶어 남긴다."""
    project = ports.project
    commit = project.head()
    problems = project.problems()
    if problems:
        return E2EGateOutcome(commit, (), "fail", EXIT_PROBLEMS, (), (), (), problems)
    started = clock().isoformat()
    with ports.repo.transaction():
        run_id = ports.repo.start_gate_run(request.run_key, request.device, commit, started)
    run = project.run(request.out_dir)
    tests = scenario_tests(scenario_ids(project.scenario_doc()), project.test_files())
    judged = judge_e2e(run, tests)
    with ports.repo.transaction():
        ports.repo.add_e2e_gate(run_id, commit, judged.checks, clock().isoformat())
        ports.repo.finish_run(run_id, clock().isoformat(), judged.verdict)
    return E2EGateOutcome(commit, judged.checks, judged.verdict, judged.exit_code,
                          judged.scenarios, run.screenshots, run.blocked, ())  # fmt: skip
