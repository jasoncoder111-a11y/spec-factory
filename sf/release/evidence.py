"""증거 묶음 유스케이스: sf evidence (T-29, F-10, AC-10.1~10.5, PRD §7.4, 7-cli-spec §5).

순서: 선행 조건(종료 3) → 해시 대조(1) → 릴리스 커밋의 시험 다시 돌리기(1) → 추적(1) → 쓰기(0).
0 이 아니면 묶음 폴더와 DB 행을 남기지 않는다. release.status 는 바꾸지 않는다 (BR-19).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import xml.etree.ElementTree as ElementTree  # nosec B405 — 공장이 띄운 pytest 의 JUnit
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn

from sf.release.domain import (
    EXIT_PREREQUISITE,
    SUMS_FILE,
    BuildResult,
    BuildResultError,
    Component,
    bundle_sums_bytes,
    parse_build_result,
    sha256sums_text,
)
from sf.release.formats import cyclonedx, xlsx_bytes, yaml_text
from sf.release.ports import (
    EvidenceRepository,
    EvidenceSource,
    GateRecord,
    NewPack,
    PackRecord,
    ReadyRelease,
    ReleaseTests,
    SpecDocument,
    TestRun,
)
from sf.release.report import STAGE_TEXT, Report, report_html
from sf.release.trace import (
    TestCase,
    Trace,
    TraceItem,
    build_trace,
    code_locations,
    junit_cases,
    test_refs,
)

PACK_DIR = "evidence"
SUMMARY = "summary.html"
TRACE_JSON = "traceability.json"
EXIT_BROKEN = 1
MAX_SOURCE = 1_000_000
RETRY = "sf evidence"
REBUILD = "바뀐 파일을 되돌리거나 sf build-kit 으로 새 묶음을 만들어 다시 빌드"
# 공장이 만드는 커밋 메시지 (sf run). 나머지는 모두 사람 작성으로 표시한다 (AC-10.4, BR-23).
_AGENT_RE = re.compile(r"#\S+ (?:테스트 작성|구현 \(시도 \d+\))")
_HOSTNAME_RE = re.compile(r'hostname="[^"]*"')
_ISSUE_STATE = {"waiting": "대기", "ready": "준비됨", "in_progress": "진행 중", "review": "검토 중",
                "needs_human": "사람 필요"}  # fmt: skip
_ITEM_RESULT = {"fail": "실패", "skipped": "건너뜀"}


@dataclass(frozen=True)
class PackPorts:
    """바깥 경계. item_keys 는 (문서 파일 이름, 본문) → 그 문서가 정의한 ID 들이다."""

    repo: EvidenceRepository
    source: EvidenceSource
    tests: ReleaseTests
    item_keys: Callable[[str, str], Iterable[str]]


@dataclass(frozen=True)
class PackRequest:
    """증거 묶음 요청. runs 는 .sf/runs, home 은 묶음에서 가릴 홈 폴더."""

    project: str
    root: Path
    runs: Path
    run_key: str
    previous: str | None
    home: Path

    @property
    def record_dir(self) -> Path:
        return self.runs / self.run_key / "evidence"

    @property
    def out(self) -> Path:
        return self.root / PACK_DIR / self.run_key


@dataclass(frozen=True)
class PackOutcome:
    """결과. message 가 있으면 멈춘 것이고 묶음은 없다. trace 는 추적까지 갔으면 있다."""

    exit_code: int
    message: str = ""
    next_step: str = ""
    detail: tuple[str, ...] = ()
    release: ReadyRelease | None = None
    trace: Trace | None = None
    path: Path | None = None
    sha256: str = ""
    files: int = 0
    human_commits: int = 0
    previous: str | None = None


class _Stopped(Exception):
    def __init__(self, outcome: PackOutcome) -> None:
        super().__init__(outcome.message)
        self.outcome = outcome


def _stop(code: int, message: str, next_step: str, detail: Sequence[str] = (),
          trace: Trace | None = None) -> NoReturn:  # fmt: skip
    raise _Stopped(PackOutcome(code, message, next_step, tuple(detail), trace=trace))


@dataclass(frozen=True)
class _Previous:
    """이전 증거 묶음과 그 추적표."""

    record: PackRecord
    trace: Mapping[str, Any]


@dataclass(frozen=True)
class _Inputs:
    """선행 조건과 해시 대조를 지난 재료."""

    package_id: str
    release: ReadyRelease
    documents: Sequence[SpecDocument]
    result: BuildResult
    result_bytes: bytes
    kit_files: Mapping[str, bytes]
    e2e: GateRecord
    e2e_junit: str
    previous: _Previous | None


@dataclass(frozen=True)
class _Judged:
    """시험과 추적의 결과. at 은 묶음을 만드는 시각."""

    run: TestRun
    trace: Trace
    at: datetime


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(body: object) -> str:
    return json.dumps(body, ensure_ascii=False, indent=2) + "\n"


# ------------------------------------------------------------------ 선행 조건 (종료 3)


def _release(ports: PackPorts, request: PackRequest) -> tuple[str, ReadyRelease]:
    package_id = ports.repo.package_id(request.project)
    release = None if package_id is None else ports.repo.ready_release(package_id)
    if package_id is None or release is None:
        _stop(EXIT_PREREQUISITE, "반입 가능(ready) 릴리스가 없습니다",
              "Windows 빌드 결과를 sf evidence --import 로 가져온 뒤 sf evidence")  # fmt: skip
    if release.pack_path is not None:
        _stop(EXIT_PREREQUISITE, f"릴리스 {release.version} 의 증거 묶음이 이미 있습니다: "
              f"{release.pack_path}", f"{release.pack_path}/{SUMMARY} 을 검토")  # fmt: skip
    if not ports.source.has_commit(release.commit):
        _stop(EXIT_PREREQUISITE, f"릴리스 커밋 {release.commit[:12]} 을 git 에서 찾을 수 없습니다",
              f"그 커밋이 있는 저장소에서 {RETRY}")  # fmt: skip
    return package_id, release


def _previous(ports: PackPorts, request: PackRequest, package_id: str) -> _Previous | None:
    record = ports.repo.pack(package_id, request.previous)
    if record is None:
        if request.previous is None:
            return None
        _stop(EXIT_PREREQUISITE, f"릴리스 {request.previous} 의 증거 묶음이 없습니다",
              "증거 묶음이 있는 릴리스 버전으로 sf evidence --previous <버전>")  # fmt: skip
    folder = request.root / record.path
    try:
        sums = (folder / SUMS_FILE).read_bytes()
        body = (folder / TRACE_JSON).read_bytes()
    except OSError:
        _stop(EXIT_PREREQUISITE, f"이전 증거 묶음의 파일이 없습니다: {folder}",
              f"{record.version} 의 증거 묶음 폴더를 되살린 뒤 {RETRY}")  # fmt: skip
    if _sha(sums) != record.sha256 or _listed(sums).get(TRACE_JSON) != _sha(body):
        _stop(EXIT_BROKEN, f"이전 증거 묶음의 해시가 다릅니다: {folder}",
              f"{record.version} 의 증거 묶음을 만든 그대로 되돌린 뒤 {RETRY}")  # fmt: skip
    if not ports.source.has_commit(record.commit):
        _stop(EXIT_PREREQUISITE, f"이전 릴리스 커밋 {record.commit[:12]} 을 git 에서 찾을 수 "
              "없습니다", f"그 커밋이 있는 저장소에서 {RETRY}")  # fmt: skip
    return _Previous(record, json.loads(body))


def _check_documents(ports: PackPorts, package_id: str, src: Path) -> Sequence[SpecDocument]:
    """공장 DB 의 명세가 릴리스 커밋의 docs/ 와 같아야 추적표가 그 릴리스의 것이다."""
    documents = ports.repo.documents(package_id)
    wrong = [doc.path for doc in documents if _document_hash(src, doc) != doc.hash]
    if wrong or not documents:
        _stop(EXIT_PREREQUISITE, "공장 DB 의 명세가 릴리스 커밋의 docs/ 와 다릅니다",
              f"릴리스 커밋의 문서로 sf check 후 {RETRY}",
              wrong or ["공장 DB 에 명세 없음"])  # fmt: skip
    return documents


def _document_hash(src: Path, doc: SpecDocument) -> str:
    path = src / "docs" / PurePosixPath(doc.path).name
    return _sha(path.read_text(encoding="utf-8").encode()) if path.is_file() else ""


def _read(path: Path, what: str, next_step: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        _stop(EXIT_PREREQUISITE, f"{what} 이 없습니다: {path}", next_step)


# ------------------------------------------------------------------ 해시 대조 (종료 1)


def _listed(sums: bytes) -> dict[str, str]:
    """`<sha256>  <경로>` 줄들 → 경로: 해시."""
    rows = (line.split("  ", 1) for line in sums.decode("utf-8-sig").splitlines() if line)
    return {row[1]: row[0] for row in rows if len(row) == 2}


def _kit_files(request: PackRequest, release: ReadyRelease) -> dict[str, bytes]:
    """빌드 묶음에서 쓰는 파일(판정표, 고지 파일, 라이선스 전문). 목록과 해시가 같아야 한다."""
    kit, back = request.root / release.kit_path, f"묶음 폴더를 되살린 뒤 {RETRY}"
    sums = _read(kit / SUMS_FILE, "빌드 묶음", back)
    if _sha(sums) != release.kit_sha256:
        _stop(EXIT_BROKEN, f"빌드 묶음 {SUMS_FILE} 의 해시가 공장 DB 와 다릅니다: {kit}", REBUILD)
    listed = _listed(sums)
    names = ["sbom.json", "release/THIRD_PARTY_NOTICES.txt",
             *(n for n in listed if n.startswith("release/licenses/"))]  # fmt: skip
    files = {name: _read(kit / name, "빌드 묶음의 파일", back) for name in names}
    wrong = [name for name, data in files.items() if listed.get(name) != _sha(data)]
    if wrong:
        _stop(
            EXIT_BROKEN, f"빌드 묶음 파일의 해시가 {SUMS_FILE} 와 다릅니다: {kit}", REBUILD, wrong
        )
    return files


def _build_result(request: PackRequest, release: ReadyRelease) -> tuple[BuildResult, bytes]:
    """가져온 build-result.json 복사본. 공장 DB 의 해시들과 맞아야 한다."""
    path = request.runs / release.build_run / "build" / "build-result.json"
    data = _read(path, "가져온 빌드 결과", f"그 파일을 되살린 뒤 {RETRY}")
    again = f"가져온 그대로의 파일로 되돌린 뒤 {RETRY}"
    try:
        result = parse_build_result(json.loads(data.decode("utf-8-sig")))
    except (ValueError, BuildResultError) as exc:
        _stop(EXIT_BROKEN, f"가져온 빌드 결과가 바뀌었습니다: {path}", again, [str(exc)])
    pairs = (("묶음", result.kit_sha256, release.kit_sha256),
             ("커밋", result.commit, release.commit),
             ("패키지", result.package_sha256, release.package_sha256),
             ("반입 묶음", result.bundle_sha256, release.bundle_sha256.lower()),
             ("반입 묶음 이름", result.bundle, release.bundle),
             ("판정", result.verdict, "pass"))  # fmt: skip
    wrong = [f"{name}: {found} (공장 DB {known})" for name, found, known in pairs if found != known]
    if wrong:
        _stop(EXIT_BROKEN, f"가져온 빌드 결과의 해시가 공장 DB 와 다릅니다: {path}", again, wrong)
    return result, data


def _e2e(ports: PackPorts, request: PackRequest, commit: str) -> tuple[GateRecord, str]:
    again = f"릴리스 커밋 {commit[:12]} 에서 sf gate e2e 후 {RETRY}"
    gate = ports.repo.last_gate("e2e", commit)
    if gate is None:
        _stop(EXIT_PREREQUISITE, f"릴리스 커밋 {commit[:12]} 의 E2E 관문 통과가 없습니다", again)
    path = request.runs / gate.run / "e2e" / "junit.xml"
    text = _read(path, "E2E 시험 결과(junit.xml)", again).decode("utf-8", errors="replace")
    try:
        ElementTree.fromstring(text)  # nosec B314
    except ElementTree.ParseError as exc:
        _stop(EXIT_PREREQUISITE, f"E2E 시험 결과를 읽지 못했습니다: {path}", again, [str(exc)])
    return gate, text


def _gather(ports: PackPorts, request: PackRequest, src: Path) -> _Inputs:
    package_id, release = _release(ports, request)
    previous = _previous(ports, request, package_id)
    ports.source.export(src, release.commit)
    documents = _check_documents(ports, package_id, src)
    e2e, junit = _e2e(ports, request, release.commit)
    kit_files = _kit_files(request, release)
    result, data = _build_result(request, release)
    return _Inputs(package_id, release, documents, result, data, kit_files, e2e, junit, previous)


# ------------------------------------------------------------------ 시험과 추적


def _is_test(path: PurePosixPath) -> bool:
    return "tests" in path.parts[:-1] or path.name.startswith("test_") or path.parts[0] == "e2e"


def _sources(src: Path) -> tuple[dict[str, str], dict[str, str]]:
    """릴리스 커밋의 (시험, 코드) 경로 → 본문. 화면은 템플릿(html)만 본다."""
    tests: dict[str, str] = {}
    code: dict[str, str] = {}
    for pattern in ("backend/**/*.py", "e2e/**/*.py", "backend/**/*.html", "frontend/**/*.html"):
        for file in sorted(src.glob(pattern)):
            path = PurePosixPath(file.relative_to(src).as_posix())
            if "migrations" in path.parts or file.stat().st_size > MAX_SOURCE:
                continue
            chosen = tests if _is_test(path) else code
            chosen[str(path)] = file.read_text(encoding="utf-8", errors="replace")
    return tests, code


def _trace_body(trace: Trace) -> dict[str, Any]:
    return {"items": [asdict(i) for i in trace.items], "rows": [asdict(r) for r in trace.rows],
            "tests": [asdict(t) for t in trace.tests]}  # fmt: skip


def _backend_cases(record_dir: Path, refs: Mapping[str, set[str]]) -> tuple[TestCase, ...]:
    try:
        text = (record_dir / "backend.xml").read_text(encoding="utf-8", errors="replace")
        return junit_cases("backend", text, refs)
    except (OSError, ElementTree.ParseError):
        return ()


def _items(ports: PackPorts, inputs: _Inputs, src: Path) -> list[TraceItem]:
    """릴리스 문서가 정의한 명세 항목. 공장 DB 에는 문서에서 지운 항목도 남아 있어 거른다."""
    names = [PurePosixPath(doc.path).name for doc in inputs.documents]
    texts = {name: (src / "docs" / name).read_text(encoding="utf-8") for name in names}
    defined = {key for name, text in texts.items() for key in ports.item_keys(name, text)}
    return [TraceItem(*i) for i in ports.repo.items(inputs.package_id)
            if i[0] in defined and i[1] != "T"]  # fmt: skip


def _judge(ports: PackPorts, request: PackRequest, inputs: _Inputs, src: Path,
           clock: Callable[[], datetime]) -> _Judged:  # fmt: skip
    """backend 시험을 다시 돌리고 추적표를 만든다. 실패·끊김이면 기록 폴더에 남기고 멈춘다."""
    record = request.record_dir
    record.mkdir(parents=True, exist_ok=True)
    test_sources, code = _sources(src)
    run = ports.tests.run(src, record)
    refs = test_refs(test_sources)
    cases = _backend_cases(record, refs)
    items = _items(ports, inputs, src)
    trace = build_trace(items, ports.repo.links(inputs.package_id),
                        (*cases, *junit_cases("e2e", inputs.e2e_junit, refs)),
                        code_locations(code))  # fmt: skip
    (record / TRACE_JSON).write_text(_json(_trace_body(trace)), encoding="utf-8")
    if run.exit_code != 0 or not cases:
        failed = [t.id for t in cases if t.verdict == "fail"]
        _stop(EXIT_BROKEN, f"릴리스 커밋의 시험이 통과하지 않았습니다 "
              f"(pytest 종료 {run.exit_code})",
              f"{record / 'backend-output.txt'} 를 보고 고친 뒤 새 릴리스",
              failed, trace)  # fmt: skip
    if trace.unreached or not trace.requirements:
        _stop(EXIT_BROKEN, "추적이 끊겼습니다 — 통과한 시험에 닿지 않는 FR "
              f"{len(trace.unreached)}개",
              "시험에 관련 ID 를 적거나 시험을 더한 뒤 새 릴리스",
              [f"{i.key} {i.title}" for i in trace.unreached] or ["명세에 FR 이 없음"],
              trace)  # fmt: skip
    return _Judged(run, trace, clock())


# ------------------------------------------------------------------ 쓰기


class _Pack:
    """묶음 폴더에 쓰기. 글에서는 이 PC 의 절대 경로를 가린다."""

    def __init__(self, out: Path, hidden: Mapping[Path, str]) -> None:
        self.out = out
        names = {str(p): text for path, text in hidden.items() for p in (path, path.resolve())
                 if len(path.parts) > 1}  # fmt: skip
        self._names = names
        longest = sorted(names, key=len, reverse=True)
        joined = "|".join(re.escape(n) for n in longest)
        # `ls -l` 출력의 소유자 이름 (에이전트 응답 원문에 나온다)
        users = "|".join(re.escape(p.name) for p, t in hidden.items() if t == "~" and p.name)
        self._owner_re = re.compile(rf"(?<=\s)(?:{users})(?=\s+(?:staff|wheel|admin)\s)")
        self._path_re = re.compile(rf"(?:{joined})(?![A-Za-z0-9_-])") if joined else None

    def mask(self, text: str, xml: bool = False) -> str:
        if self._path_re is None:
            return text
        found = self._path_re.sub(lambda m: self._names[m.group()], text)
        found = self._owner_re.sub("<user>", found)
        if xml:
            return re.sub("<(project|user)>", r"&lt;\1&gt;", found)
        return found

    def raw(self, name: str, data: bytes) -> None:
        path = self.out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def text(self, name: str, text: str) -> None:
        self.raw(name, self.mask(text).encode())

    def json(self, name: str, body: object) -> None:
        self.text(name, _json(body))

    def junit(self, name: str, text: str) -> None:
        self.raw(name, self.mask(_HOSTNAME_RE.sub('hostname="-"', text), xml=True).encode())

    def seal(self) -> tuple[str, int]:
        """SHA256SUMS 를 쓰고 (그 해시, 파일 수)를 돌려준다."""
        files = [p for p in self.out.rglob("*") if p.is_file()]
        text = sha256sums_text(
            {p.relative_to(self.out).as_posix(): _sha(p.read_bytes()) for p in files}
        )
        self.raw(SUMS_FILE, text.encode())
        return _sha(text.encode()), len(files)


def _read_log(path: str | None) -> str | None:
    if not path or not Path(path).is_file():
        return None
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _write_tests(pack: _Pack, request: PackRequest, inputs: _Inputs) -> None:
    """시험 결과: JUnit, 출력, 커버리지, E2E 스크린샷."""
    record = request.record_dir
    pack.junit("junit/backend.xml", (record / "backend.xml").read_text(encoding="utf-8"))
    pack.junit("junit/e2e.xml", inputs.e2e_junit)
    for name in ("backend-output.txt", "coverage.txt"):
        pack.text(f"junit/{name}", _read_log(str(record / name)) or "")
    shots = request.runs / inputs.e2e.run / "e2e" / "screenshots"
    for shot in sorted(p for p in shots.rglob("*") if p.is_file()):
        pack.raw(f"screenshots/{shot.relative_to(shots).as_posix()}", shot.read_bytes())


def _write_trace(pack: _Pack, trace: Trace) -> None:
    pack.json(TRACE_JSON, _trace_body(trace))
    heads = ("BR", "FR", "US", "SC", "WF", "API", "ENT", "코드", "시험", "판정")
    rows = [[value if isinstance(value, str) else "\n".join(value)
             for value in asdict(row).values()] for row in trace.rows]  # fmt: skip
    words = {"pass": "통과", "fail": "실패", "skipped": "건너뜀"}
    tests = [[t.id, t.suite, " ".join(t.refs), words[t.verdict]] for t in trace.tests]
    pack.raw("traceability.xlsx", xlsx_bytes((
        ("추적표", [heads, *rows]), ("시험", [("시험", "묶음", "관련 ID", "판정"), *tests]),
    )))  # fmt: skip


def _write_gates(pack: _Pack, request: PackRequest, gates: Sequence[GateRecord]) -> list[Any]:
    """analysis/checks.json 과 검사 원문. 원문이 디스크에 없으면 file 은 null."""
    bodies = []
    for gate in gates:
        checks = []
        for check in gate.checks:
            body = asdict(check)
            path = request.root / body.pop("output_path")
            name = f"analysis/{gate.gate}/{path.name}"
            if gate.gate == "build":
                name = "bundle/build-result.json"
            elif path.is_file():
                pack.text(name, _read_log(str(path)) or "")
            else:
                name = ""
            checks.append({**body, "file": name or None})
        bodies.append({"gate": gate.gate, "run": gate.run, "commit": gate.commit,
                       "finished_at": gate.finished_at, "checks": checks})  # fmt: skip
    pack.json("analysis/checks.json", bodies)
    return bodies


def _gates(ports: PackPorts, inputs: _Inputs, approvals: Sequence[Mapping[str, Any]]
           ) -> list[GateRecord]:  # fmt: skip
    """backend 관문은 backend 승인이 가리키는 커밋의 것이다 (화면 커밋만큼 앞설 수 있다, BR-14)."""
    backend = [a["target"] for a in approvals if a["stage"] == "backend"]
    found = (ports.repo.last_gate("backend", backend[-1] if backend else inputs.release.commit),
             inputs.e2e, ports.repo.last_gate("build", inputs.release.commit))  # fmt: skip
    return [gate for gate in found if gate is not None]


def _reproduction(ports: PackPorts, request: PackRequest, inputs: _Inputs, run: TestRun,
                  gates: Sequence[GateRecord]) -> dict[str, Any]:  # fmt: skip
    release = inputs.release
    tools = {(c.tool, c.tool_version) for gate in gates for c in gate.checks}
    tools.add(("릴리스 시험", run.tool_version))
    versions = {a["prompt_version"] for a in ports.repo.attempts(inputs.package_id)}
    return {
        "project": request.project, "version": release.version, "commit": release.commit,
        "python": inputs.result.python, "kit_sha256": release.kit_sha256,
        "package_sha256": release.package_sha256, "bundle_sha256": release.bundle_sha256,
        "documents": [{"path": d.path, "kind": d.kind, "version": d.version, "sha256": d.hash}
                      for d in inputs.documents],
        "models": [dict(m) for m in ports.repo.models(inputs.package_id)],
        "prompt_versions": sorted(v for v in versions if v),
        "tools": [{"name": name, "version": version} for name, version in sorted(tools)],
    }  # fmt: skip


def _commits(ports: PackPorts, inputs: _Inputs) -> list[dict[str, str]]:
    since = inputs.previous.record.commit if inputs.previous else None
    found = ports.source.commits(since, inputs.release.commit)
    return [{"sha": sha, "date": date, "subject": subject,
             "author_kind": "agent" if _AGENT_RE.fullmatch(subject) else "human"}
            for sha, date, subject in found]  # fmt: skip


def _compare(before: Mapping[str, str], after: Mapping[str, str]) -> dict[str, list[str]]:
    return {"added": sorted(after.keys() - before.keys()),
            "removed": sorted(before.keys() - after.keys()),
            "changed": sorted(k for k in before.keys() & after.keys()
                              if before[k] != after[k])}  # fmt: skip


def _diff(ports: PackPorts, inputs: _Inputs, trace: Trace) -> dict[str, Any] | None:
    """이전 릴리스와의 차이: 명세 항목, 파일, 시험(판정이나 관련 ID) (AC-10.5)."""
    if inputs.previous is None:
        return None
    old, body = inputs.previous.record, inputs.previous.trace
    before = {t["id"]: t["verdict"] for t in body["tests"]}
    after = {t.id: str(t.verdict) for t in trace.tests}
    tests = _compare({t["id"]: f"{t['verdict']} {t['refs']}" for t in body["tests"]},
                     {t.id: f"{t.verdict} {list(t.refs)}" for t in trace.tests})  # fmt: skip
    files = ports.source.changed_files(old.commit, inputs.release.commit)
    return {
        "from": old.version, "to": inputs.release.version,
        "items": _compare({i["key"]: i["hash"] for i in body["items"]},
                          {i.key: i.hash for i in trace.items}),
        "files": [{"status": status, "path": path} for status, path in files
                  if not path.startswith(f"{PACK_DIR}/")],
        "tests": {how: [{"id": key, "before": before.get(key), "after": after.get(key)}
                        for key in keys] for how, keys in tests.items()},
    }  # fmt: skip


def _approved_stages(inputs: _Inputs, approvals: Sequence[Mapping[str, Any]]) -> list[str]:
    """이 릴리스의 문서 판·커밋에 유효한 승인이 있는 단계."""
    current = {d.kind: d.hash for d in inputs.documents}
    return sorted({a["stage"] for a in approvals if a["valid"] and a["decision"] == "approved"
                   and current.get(a["stage"], a["target_hash"]) == a["target_hash"]})  # fmt: skip


def _unresolved(ports: PackPorts, inputs: _Inputs, trace: Trace,
                approvals: Sequence[Mapping[str, Any]]) -> list[tuple[str, list[str]]]:  # fmt: skip
    """미해결 사항: 숨기지 않고 보고서 앞에 적는다 (PRD §7.4)."""
    current = {d.hash for d in inputs.documents}
    approved = _approved_stages(inputs, approvals)
    checked = [a for a in approvals if a["target_hash"] in current
               or a["stage"] in ("backend", "final")]  # fmt: skip
    items = [f"[{_ITEM_RESULT[i['result']]}] {STAGE_TEXT.get(a['stage'], a['stage'])} — "
             f"{i['text']}: {i['comment'] or '-'}" for a in checked for i in a["items"]
             if i["result"] in _ITEM_RESULT]  # fmt: skip
    skipped = [f"검사 {c.no} {c.name}: {c.note or '-'}" for c in inputs.result.checks
               if c.verdict == "skipped" and c.note.strip() != "맥"]  # fmt: skip
    return [
        ("승인이 없는 문서", [f"{d.path} {d.version}" for d in inputs.documents
                       if d.kind not in approved]),
        ("끝나지 않은 이슈", [f"{key} {title} ({_ISSUE_STATE.get(state, state)})"
                       for key, title, state
                       in ports.repo.open_issues(inputs.package_id)]),
        ("건너뛰거나 실패한 수동 확인 항목", items),
        ("Windows 빌드에서 생략한 검사", skipped),
        ("통과한 시험이 없는 업무 규칙", [f"{i.key} {i.title}" for i in trace.untested_rules]),
    ]  # fmt: skip


def _write_logs(ports: PackPorts, pack: _Pack, package_id: str) -> None:
    lines = []
    for attempt in ports.repo.attempts(package_id):
        texts = {k: _read_log(attempt[k]) for k in ("prompt", "response")}
        masked = {k: None if t is None else pack.mask(t) for k, t in texts.items()}
        lines.append(json.dumps({**attempt, **masked}, ensure_ascii=False) + "\n")
    pack.text("agent-log.jsonl", "".join(lines))


def _write_kit_files(pack: _Pack, inputs: _Inputs, project: str, created_at: str
                     ) -> list[Component]:  # fmt: skip
    """고지 파일·라이선스 전문(바이트 그대로), 반입 목록, CycloneDX SBOM."""
    for name, data in inputs.kit_files.items():
        if name.startswith("release/"):
            pack.raw(name.removeprefix("release/"), data)
    pack.raw("bundle/build-result.json", inputs.result_bytes)
    pack.raw("bundle/SHA256SUMS.txt", bundle_sums_bytes(inputs.result.bundle_sums or ""))
    sbom = json.loads(inputs.kit_files["sbom.json"])
    components = [Component(**c) for c in sbom["components"]]
    pack.json("sbom.cdx.json", cyclonedx(project, inputs.release.version, created_at, components))
    return components


def _write(ports: PackPorts, request: PackRequest, inputs: _Inputs, judged: _Judged,
           pack: _Pack) -> int:  # fmt: skip
    """묶음 파일을 모두 쓰고 사람 작성 커밋 수를 돌려준다. SHA256SUMS 는 seal 이 쓴다."""
    trace, now = judged.trace, judged.at
    _write_tests(pack, request, inputs)
    _write_trace(pack, trace)
    approvals = ports.repo.approvals(inputs.package_id, inputs.release.final_approval_id)
    records = _gates(ports, inputs, approvals)
    gates = _write_gates(pack, request, records)
    components = _write_kit_files(pack, inputs, request.project, now.isoformat())
    facts = _reproduction(ports, request, inputs, judged.run, records)
    commits, diff = _commits(ports, inputs), _diff(ports, inputs, trace)
    pack.text("reproduction.yaml", yaml_text(facts))
    pack.json("approvals.json", [{k: v for k, v in a.items() if k != "target_hash"}
                                 for a in approvals])  # fmt: skip
    pack.json("commits.json", commits)
    if diff is not None:
        pack.json("diff.json", diff)
    _write_logs(ports, pack, inputs.package_id)
    pack.text(SUMMARY, report_html(Report(
        request.project, inputs.release.version, now.astimezone().date().isoformat(),
        inputs.release.commit, trace, judged.run.coverage, _approved_stages(inputs, approvals),
        gates, approvals, commits, components, facts, diff,
        _unresolved(ports, inputs, trace, approvals),
    )))  # fmt: skip
    return sum(1 for c in commits if c["author_kind"] == "human")


def _discard(out: Path) -> None:
    """덜 된 묶음을 지운다. evidence/ 는 비었을 때만 지운다."""
    shutil.rmtree(out, ignore_errors=True)
    if out.parent.is_dir() and not any(out.parent.iterdir()):
        out.parent.rmdir()


def _make(ports: PackPorts, request: PackRequest, clock: Callable[[], datetime],
          src: Path) -> PackOutcome:  # fmt: skip
    inputs = _gather(ports, request, src)
    judged = _judge(ports, request, inputs, src, clock)
    out = request.out
    previous = inputs.previous.record if inputs.previous else None
    out.mkdir(parents=True)
    try:
        pack = _Pack(out, {src: "<project>", request.root: "<project>", request.home: "~"})
        human = _write(ports, request, inputs, judged, pack)
        sha256, files = pack.seal()
        record = NewPack(inputs.release.id, previous.id if previous else None, str(out), sha256,
                         str(out / SUMMARY))  # fmt: skip
        ports.repo.add_pack(record, judged.at.isoformat())
    except BaseException:
        _discard(out)
        raise
    return PackOutcome(0, release=inputs.release, trace=judged.trace, path=out, sha256=sha256,
                       files=files, human_commits=human,
                       previous=previous.version if previous else None)  # fmt: skip


def make_pack(ports: PackPorts, request: PackRequest, clock: Callable[[], datetime]
              ) -> PackOutcome:  # fmt: skip
    """증거 묶음을 만든다. 0 만듦, 1 해시 불일치·시험 실패·추적 끊김, 3 선행 조건."""
    with tempfile.TemporaryDirectory(prefix="sf-evidence-") as folder:
        try:
            return _make(ports, request, clock, Path(folder) / "src")
        except _Stopped as stopped:
            return stopped.outcome
