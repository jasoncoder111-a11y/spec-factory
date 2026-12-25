"""릴리스 컨텍스트 유스케이스 (아키텍처 §3.2).

T-26: sf build-kit (F-15, AC-15.6, BR-17, BR-18, BR-28, NFR-08, A-05, 7-cli-spec §5).
선행 조건이 모자라면 아무것도 만들지 않고 종료 3. 묶음을 만들다 멈추면(내려받기 실패 3, 빠진 간접
의존성 3, 금지 1, 불명·승인 없는 조건부 2) 묶음 폴더를 지우고 판정표는 기록 폴더에 남긴다.
통과하면 release·build_kit·sbom_component 를 한 트랜잭션으로 쓴다. run 은 선행 조건을 넘으면 남는다.
T-27: sf evidence --import (AC-15.5, BR-19, 7-cli-spec §5). build-result.json 을 검사하고, 거부하면
아무것도 쓰지 않는다. 받으면 파일을 실행 기록 폴더에 복사하고 한 트랜잭션으로 기록한다.
T-28: 묶음의 release/ 폴더(고지 파일·라이선스 전문·설명서·묶음 시점 증거 요약)와 고지 목록 검사
(F-17). 실행용 wheel 이 packaging/notices.json 에 빠졌으면 종료 3.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tomllib
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sf.release.domain import (
    EXIT_PREREQUISITE,
    REAPPROVE_FINAL,
    SUMS_FILE,
    BuildResult,
    BuildResultError,
    Component,
    Source,
    Use,
    accepts_another_result,
    final_message,
    final_state,
    is_exact_version,
    judge_component,
    judge_wheel,
    kit_exit_code,
    license_from_metadata,
    lock_text,
    metadata_fields,
    missing_dependencies,
    normalize_name,
    notice_source,
    own_code,
    parse_build_result,
    python_installer_name,
    release_status_after,
    requires_dist,
    sha256sums_text,
    shipped_uses,
    smoke_verdict,
    summary,
)
from sf.release.handover import (
    KitIdentity,
    kit_summary,
    license_files,
    missing_notices,
    notices_text,
    readme_text,
)
from sf.release.markers import MarkerError
from sf.release.ports import (
    BuildImport,
    DownloadFailed,
    FinalApprovalRecord,
    KitRecord,
    KitSource,
    NewKit,
    PythonFetcher,
    ReleaseRepository,
    WheelDownloader,
)
from sf.release.requirements import Pin, RequirementsError, read_pins

BASE_REQ = "backend/requirements/base.txt"
DEV_REQ = "backend/requirements/dev.txt"
BUILD_REQ = "packaging/requirements-build.txt"
E2E_REQ = "e2e/requirements.txt"  # 패키지 실행 시험(검사 17)의 Playwright (T-27)
BUILD_SCRIPT = "packaging/build.ps1"
ALLOWLIST = "license-allowlist.toml"
NOTICES = "packaging/notices.json"
README = "packaging/docs/README.txt"  # 설치·사용 설명서 틀 (T-28)
REQUIRED_FILES = (BASE_REQ, DEV_REQ, BUILD_REQ, E2E_REQ, BUILD_SCRIPT, README, ALLOWLIST)
RELEASE_DIR = "release"  # 반입 묶음 재료 (T-28)
TXT_ENCODING = "utf-8-sig"  # Windows 메모장에서 바로 열리게 BOM 을 붙인다
FIX_NOTICES = (
    "packaging/notices.json 에 빠진 항목(name·version·license·text)을 더해 커밋한 뒤 sf build-kit"
)
KIT_DIR = "build-kit"
FILTERED_LIST = "requirements.filtered.txt"
DOWNLOAD_ERROR = "download-error.txt"
SBOM = "sbom.json"
LOCK = "requirements.lock.txt"
A05_HINT = (
    "A-05 대처: 순수 Python 대체재로 바꾸거나, 빌드 PC 에서 wheel 을 한 번 만들어 보관한 뒤 "
    "요구 파일에 고정한다"
)
_RUN_VERDICT = {0: "pass", 1: "fail", 2: "needs_human"}
_CHUNK = 1 << 20


@dataclass(frozen=True)
class Problem:
    """종료 3 의 까닭 하나와 다음 할 일. detail 은 화면에서 들여 쓴 아래 줄."""

    message: str
    next_step: str
    detail: tuple[str, ...] = ()


@dataclass(frozen=True)
class KitPorts:
    repo: ReleaseRepository
    source: KitSource
    downloader: WheelDownloader
    fetcher: PythonFetcher


@dataclass(frozen=True)
class KitRequest:
    """묶음 요청. python·version 은 설정·옵션의 날 값(검사 전), out 은 묶음 폴더."""

    project: str
    root: Path
    out: Path
    record_dir: Path  # .sf/runs/<RUN-ID>/build-kit
    cache_dir: Path
    run_key: str
    device: str
    python: str | None
    version: str | None


@dataclass(frozen=True)
class KitOutcome:
    exit_code: int
    problems: tuple[Problem, ...] = ()
    commit: str = ""
    approval: FinalApprovalRecord | None = None
    python: str = ""
    version: str = ""
    wheels: int = 0
    components: tuple[Component, ...] = ()
    kit: Path | None = None
    sha256: str = ""
    sbom_record: Path | None = None


@dataclass(frozen=True)
class _Ready:
    commit: str
    approval: FinalApprovalRecord
    python: str
    version: str
    package_id: str
    pins: tuple[Pin, ...]
    uses: Mapping[str, Use]
    notices: tuple[Mapping[str, str], ...]
    exceptions: tuple[Mapping[str, object], ...]


@dataclass(frozen=True)
class _Wheel:
    name: str
    version: str
    sha256: str
    license: str
    requires: tuple[str, ...] = field(default=())


# ---------------------------------------------------------------- 선행 조건


def _approval_problems(
    ports: KitPorts, commit: str
) -> tuple[FinalApprovalRecord | None, list[Problem]]:
    state, record = final_state(ports.repo.final_approvals(commit))
    if record is not None:
        return record, []
    return None, [Problem(final_message(state), REAPPROVE_FINAL)]


def _pending_problems(ports: KitPorts) -> list[Problem]:
    pending = [p for p in ports.source.uncommitted() if not p.startswith(f"{KIT_DIR}/")]
    if not pending:
        return []
    return [Problem("커밋하지 않은 변경이 있습니다", "변경을 되돌리거나 커밋한 뒤 "
                    f"{REAPPROVE_FINAL}", tuple(pending))]  # fmt: skip


def _setting_problems(request: KitRequest) -> list[Problem]:
    found = []
    if request.python is None:
        found.append(Problem("sf.toml 에 [build] python 이 없습니다 (Windows 대상 Python x.y.z)",
                             'sf.toml 에 [build] python = "3.15.3" 처럼 적고 커밋한 뒤 '
                             "sf build-kit"))  # fmt: skip
    elif not is_exact_version(request.python):
        found.append(Problem(f"sf.toml [build] python 이 정확한 x.y.z 꼴이 아닙니다: "
                             f"{request.python}", "[build] python 을 x.y.z 로 고쳐 커밋한 뒤 "
                             "sf build-kit"))  # fmt: skip
    if request.version is None:
        found.append(Problem("릴리스 버전이 없습니다 (--version x.y.z 또는 sf.toml [project] "
                             "version)", "sf build-kit --version x.y.z"))  # fmt: skip
    elif not is_exact_version(request.version):
        found.append(Problem(f"릴리스 버전이 x.y.z 꼴이 아닙니다: {request.version} "
                             "(--version 또는 sf.toml [project] version)",
                             "sf build-kit --version x.y.z"))  # fmt: skip
    return found


def _file_problems(root: Path) -> list[Problem]:
    missing = [rel for rel in REQUIRED_FILES if not (root / rel).is_file()]
    if not missing:
        return []
    return [Problem(f"요구 파일이 없습니다: {', '.join(missing)}",
                    "빠진 파일을 만들어 커밋한 뒤 sf build-kit", tuple(missing))]  # fmt: skip


def _notices(root: Path) -> tuple[tuple[Mapping[str, str], ...], list[Problem]]:
    """packaging/notices.json: name·version·license·text 를 가진 객체 목록이어야 한다.

    text 는 라이선스 전문이라 비어 있으면 안 된다 (T-28).
    """
    path = root / NOTICES
    fix = "packaging/notices.json 을 고쳐 커밋한 뒤 sf build-kit"
    if not path.is_file():
        return (), [Problem(f"{NOTICES} 이 없습니다 (화면 자원·글꼴 목록)", fix)]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        return (), [Problem(f"{NOTICES} 이 깨졌습니다: {exc}", fix)]
    keys = ("name", "version", "license")
    valid = isinstance(data, list) and all(
        isinstance(e, dict) and all(isinstance(e.get(k), str) for k in keys) for e in data
    )
    if not valid:
        return (), [Problem(f"{NOTICES} 형식이 다릅니다: name·version·license 가 있는 목록", fix)]
    no_text = tuple(f"{e['name']} {e['version']}" for e in data
                    if not isinstance(e.get("text"), str) or not e["text"].strip())  # fmt: skip
    if no_text:
        return (), [Problem(f"{NOTICES} 에 라이선스 전문(text)이 없는 항목이 있습니다",
                            FIX_NOTICES, no_text)]  # fmt: skip
    return tuple({k: str(e[k]) for k in (*keys, "text")} for e in data), []


def _exceptions(root: Path) -> tuple[tuple[Mapping[str, object], ...], list[Problem]]:
    try:
        data = tomllib.loads((root / ALLOWLIST).read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        return (), [Problem(f"{ALLOWLIST} 이 깨졌습니다: {exc}", f"{ALLOWLIST} 를 고쳐 커밋한 뒤 "
                            "sf build-kit")]  # fmt: skip
    rows = data.get("exception", [])
    return tuple(r for r in rows if isinstance(r, dict)) if isinstance(rows, list) else (), []


def _release_problems(ports: KitPorts, request: KitRequest) -> tuple[str, list[Problem]]:
    package_id = ports.repo.package_id(request.project)
    if package_id is None:
        return "", [Problem("공장 DB 에 이 프로젝트가 없습니다", "sf check 후 sf plan")]
    version = request.version or ""
    if is_exact_version(version) and ports.repo.release_exists(package_id, version):
        return package_id, [Problem(f"버전 {version} 의 릴리스가 이미 있습니다",
                                    "sf build-kit --version <새 버전>")]  # fmt: skip
    return package_id, []


def _out_problems(out: Path) -> list[Problem]:
    if out.exists():
        return [Problem(f"묶음 폴더가 이미 있습니다: {out}", "다른 --out 경로로 sf build-kit")]
    return []


def _pins(root: Path, python: str) -> tuple[tuple[Pin, ...], dict[str, Use], list[Problem]]:
    """받을 목록(실행 + 빌드 + 관문)과 쓰임: runtime(base) > build > gate(dev, e2e)."""
    files: tuple[tuple[str, Use], ...] = ((BASE_REQ, "runtime"), (BUILD_REQ, "build"),
                                          (DEV_REQ, "gate"), (E2E_REQ, "gate"))  # fmt: skip
    try:
        pins = read_pins([root / rel for rel, _ in files], python)
        uses: dict[str, Use] = {}
        for rel, use in files:
            for pin in read_pins([root / rel], python):
                uses.setdefault(normalize_name(pin.name), use)
    except RequirementsError as exc:
        return (), {}, [Problem(str(exc), "요구 파일을 == 로 고정·수정해 커밋한 뒤 sf build-kit")]
    return tuple(pins), uses, []


def _prerequisites(ports: KitPorts, request: KitRequest) -> _Ready | KitOutcome:
    """모자란 것을 모두 모은다. 하나라도 있으면 종료 3 결과."""
    commit = ports.source.head()
    approval, problems = _approval_problems(ports, commit)
    problems += _pending_problems(ports) + _setting_problems(request)
    problems += _file_problems(request.root)
    notices, notice_problems = _notices(request.root)
    package_id, release_problems = _release_problems(ports, request)
    problems += notice_problems + release_problems + _out_problems(request.out)
    if problems or approval is None:
        return KitOutcome(EXIT_PREREQUISITE, tuple(problems), commit)
    python, version = str(request.python), str(request.version)
    exceptions, allow_problems = _exceptions(request.root)
    pins, uses, pin_problems = _pins(request.root, python)
    if allow_problems or pin_problems:
        return KitOutcome(EXIT_PREREQUISITE, tuple(allow_problems + pin_problems), commit)
    return _Ready(commit, approval, python, version, package_id, pins, uses, notices, exceptions)


# ---------------------------------------------------------------- wheel 읽기


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _metadata(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist()
                 if n.count("/") == 1 and n.endswith(".dist-info/METADATA")]  # fmt: skip
        if not names:
            return ""
        return archive.read(names[0]).decode("utf-8", errors="replace")


def _read_wheel(path: Path) -> _Wheel:
    text = _metadata(path)
    fields = dict(metadata_fields(text))
    parts = path.name.split("-")
    name = fields.get("Name") or parts[0]
    version = fields.get("Version") or (parts[1] if len(parts) > 1 else "")
    return _Wheel(name, version, _sha256(path), license_from_metadata(text),
                  tuple(requires_dist(text)))  # fmt: skip


def _missing(wheels: Sequence[_Wheel], python: str) -> list[str]:
    """빠진 간접 의존성: `이름 ← 요구한 wheel` 줄들."""
    present = {normalize_name(w.name) for w in wheels}
    found: dict[str, list[str]] = {}
    for wheel in wheels:
        for name in missing_dependencies(wheel.requires, present, python):
            found.setdefault(name, []).append(f"{wheel.name} {wheel.version}")
    return [f"{name} ← {', '.join(by)}" for name, by in sorted(found.items())]


# ---------------------------------------------------------------- 판정·묶음


def _components(ready: _Ready, wheels: Sequence[_Wheel], project: str) -> tuple[Component, ...]:
    """wheel(이름순), notices.json 의 wheel 이 아닌 항목(쓰임 runtime), 생성 코드 1행."""
    requires = {normalize_name(w.name): w.requires for w in wheels}
    names, uses = set(requires), shipped_uses(ready.uses, requires, ready.python)
    judged = [judge_wheel(w.name, w.version, w.license, uses.get(normalize_name(w.name)),
                          ready.exceptions)
              for w in sorted(wheels, key=lambda w: normalize_name(w.name))]  # fmt: skip
    for entry in ready.notices:
        if normalize_name(entry["name"]) in names:
            continue
        kind: tuple[Source, Use | None] = (notice_source(entry["license"]), "runtime")
        judged.append(judge_component(entry["name"], entry["version"], entry["license"],
                                      kind, ready.exceptions))  # fmt: skip
    judged.append(own_code(project, ready.version))
    return tuple(judged)


def sbom_document(ready_commit: str, version: str, python: str,
                  components: Iterable[Component]) -> dict[str, Any]:  # fmt: skip
    """sbom.json 본문."""
    items = list(components)
    return {"commit": ready_commit, "version": version, "python": python,
            "components": [asdict(c) for c in items], "summary": summary(items)}  # fmt: skip


def _write_json(path: Path, body: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _stopped(ready: _Ready, problem: Problem, wheels: int = 0) -> KitOutcome:
    return KitOutcome(EXIT_PREREQUISITE, (problem,), ready.commit, ready.approval, ready.python,
                      ready.version, wheels)  # fmt: skip


def _download(ports: KitPorts, request: KitRequest, ready: _Ready) -> KitOutcome | None:
    listing = request.record_dir / FILTERED_LIST
    listing.write_text("".join(f"{p.name}=={p.version}\n" for p in ready.pins), encoding="utf-8")
    try:
        ports.downloader.download(listing, request.out / "wheelhouse", ready.python,
                                  request.cache_dir)  # fmt: skip
    except DownloadFailed as exc:
        (request.record_dir / DOWNLOAD_ERROR).write_text(f"{exc}\n", encoding="utf-8")
        lines = tuple(line for line in str(exc).splitlines() if line.strip())
        problem = Problem("Windows wheel 을 받지 못했습니다", "요구 파일을 고친 뒤 sf build-kit",
                          (*lines, A05_HINT))  # fmt: skip
        return _stopped(ready, problem)
    return None


def _installer(ports: KitPorts, request: KitRequest, ready: _Ready) -> Path | KitOutcome:
    """캐시에 있으면 그것, 없으면 python.org 에서 캐시로 받는다."""
    cached = request.cache_dir / "python" / python_installer_name(ready.python)
    if cached.is_file():
        return cached
    try:
        ports.fetcher.fetch(ready.python, cached)
    except DownloadFailed as exc:
        return _stopped(ready, Problem(f"Python {ready.python} 설치 파일을 받지 못했습니다: {exc}",
                                       "네트워크를 확인한 뒤 sf build-kit"))  # fmt: skip
    return cached


def _evidence(repo: ReleaseRepository, ready: _Ready) -> dict[str, list[dict[str, Any]]]:
    """증거 요약의 승인·관문. backend 관문은 유효한 backend 승인이 가리키는 커밋의 것이다.

    화면 이슈는 backend 승인을 무효로 하지 않으므로 그 커밋은 HEAD 보다 앞설 수 있다 (BR-14).
    """
    backend = repo.valid_backend_approval()
    approvals = [] if backend is None else [{"stage": "backend", **asdict(backend)}]
    approvals.append({"stage": "final", "approver": ready.approval.approver,
                      "decided_at": ready.approval.decided_at, "commit": ready.commit})  # fmt: skip
    passes = (repo.last_gate_pass("backend", backend.commit if backend else ready.commit),
              repo.last_gate_pass("e2e", ready.commit))  # fmt: skip
    gates = [{**asdict(p), "checks": [{"no": no, "name": name, "verdict": verdict}
                                      for no, name, verdict in p.checks]}
             for p in passes if p is not None]  # fmt: skip
    return {"approvals": approvals, "gates": gates}


def _write_release(repo: ReleaseRepository, request: KitRequest, ready: _Ready,
                   components: tuple[Component, ...], created_at: str) -> None:  # fmt: skip
    """release/ 폴더: 고지 파일, 라이선스 전문, 설명서, 묶음 시점 증거 요약 (T-28, F-17)."""
    kit = KitIdentity(request.project, ready.version, ready.commit, ready.python)
    folder = request.out / RELEASE_DIR
    template = (request.root / README).read_text(encoding="utf-8-sig")
    texts = {"THIRD_PARTY_NOTICES.txt": notices_text(kit, ready.notices),
             "README.txt": readme_text(template, kit)}  # fmt: skip
    texts.update({f"licenses/{n}": text for n, text in license_files(ready.notices).items()})
    (folder / "licenses").mkdir(parents=True)
    for name, text in texts.items():
        (folder / name).write_text(text, encoding=TXT_ENCODING)
    body = kit_summary(kit, created_at, _evidence(repo, ready), components, ready.exceptions)
    _write_json(folder / "evidence-summary.json", body)


def _assemble(ports: KitPorts, request: KitRequest, installer: Path,
              components: tuple[Component, ...], wheels: Sequence[_Wheel]) -> str:  # fmt: skip
    """src·설치 파일·build.ps1·lock·sbom.json·SHA256SUMS 를 쓰고 SHA256SUMS 의 해시를 돌려준다."""
    out = request.out
    ports.source.export(out / "src")
    shutil.copyfile(installer, out / installer.name)
    shutil.copyfile(out / "src" / BUILD_SCRIPT, out / "build.ps1")
    (out / LOCK).write_text(lock_text([(w.name, w.version, w.sha256) for w in wheels]),
                            encoding="utf-8")  # fmt: skip
    body = json.loads((request.record_dir / SBOM).read_text(encoding="utf-8"))
    _write_json(out / SBOM, body)
    hashes = {p.relative_to(out).as_posix(): _sha256(p) for p in out.rglob("*") if p.is_file()}
    (out / SUMS_FILE).write_text(sha256sums_text(hashes), encoding="utf-8")
    return _sha256(out / SUMS_FILE)


def _build(
    ports: KitPorts, request: KitRequest, ready: _Ready, clock: Callable[[], datetime]
) -> KitOutcome:
    request.record_dir.mkdir(parents=True, exist_ok=True)
    failed = _download(ports, request, ready)
    if failed is not None:
        return failed
    wheels = [_read_wheel(p) for p in sorted((request.out / "wheelhouse").glob("*.whl"))]
    try:
        missing = _missing(wheels, ready.python)
    except MarkerError as exc:
        missing = [f"Requires-Dist 표지를 읽지 못했습니다: {exc}"]
    if missing:
        return _stopped(ready, Problem(f"고정되지 않은 간접 의존성: "
                                       f"{', '.join(m.split(' ')[0] for m in missing)}",
                                       "요구 파일에 == 로 고정해 더하고 커밋한 뒤 sf build-kit",
                                       tuple(missing)), len(wheels))  # fmt: skip
    components = _components(ready, wheels, request.project)
    unlisted = missing_notices(components, ready.notices)
    if unlisted:
        return _stopped(ready, Problem(f"{NOTICES} 에 실행용 wheel 의 고지가 빠졌습니다",
                                       FIX_NOTICES, tuple(unlisted)), len(wheels))  # fmt: skip
    record = request.record_dir / SBOM
    _write_json(record, sbom_document(ready.commit, ready.version, ready.python, components))
    code = kit_exit_code(components)
    result = KitOutcome(code, (), ready.commit, ready.approval, ready.python, ready.version,
                        len(wheels), components, None, "", record)  # fmt: skip
    if code:
        return result
    installer = _installer(ports, request, ready)
    if isinstance(installer, KitOutcome):
        return installer
    _write_release(ports.repo, request, ready, components, clock().isoformat())
    sha = _assemble(ports, request, installer, components, wheels)
    kit = NewKit(ready.package_id, ready.version, ready.commit, ready.approval.id,
                 str(request.out), sha, ready.python, len(wheels))  # fmt: skip
    with ports.repo.transaction():
        ports.repo.add_kit(kit, components, clock().isoformat())
    return KitOutcome(0, (), ready.commit, ready.approval, ready.python, ready.version,
                      len(wheels), components, request.out, sha, record)  # fmt: skip


def _discard(out: Path, created: Sequence[Path]) -> None:
    """멈춘 묶음 폴더와 이번에 새로 만든 빈 상위 폴더를 지운다 (부분 결과를 남기지 않음)."""
    shutil.rmtree(out, ignore_errors=True)
    for folder in created:
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def make_kit(ports: KitPorts, request: KitRequest, clock: Callable[[], datetime]) -> KitOutcome:
    """빌드 묶음을 만든다. 0 생성, 1 금지, 2 불명·승인 없는 조건부, 3 선행 조건·내려받기 실패."""
    ready = _prerequisites(ports, request)
    if isinstance(ready, KitOutcome):
        return ready
    created = [p for p in request.out.parents if not p.exists()]
    with ports.repo.transaction():
        run_id = ports.repo.start_build_run(request.run_key, request.device, ready.commit,
                                            clock().isoformat())  # fmt: skip
    outcome = KitOutcome(EXIT_PREREQUISITE)
    try:
        outcome = _build(ports, request, ready, clock)
    finally:
        if outcome.exit_code:
            _discard(request.out, created)
        with ports.repo.transaction():
            ports.repo.finish_run(run_id, clock().isoformat(),
                                  _RUN_VERDICT.get(outcome.exit_code, "fail"))  # fmt: skip
    return outcome


# ---------------------------------------------------------------- 빌드 결과 가져오기 (T-27)

EXIT_REFUSED = 1
RESULT_COPY = "build-result.json"
RETRY_IMPORT = "맞는 묶음으로 빌드한 build-result.json 으로 sf evidence --import"


@dataclass(frozen=True)
class ImportRequest:
    """가져오기 요청. copy_dir 는 .sf/runs/<RUN-ID>/build."""

    project: str
    path: Path
    copy_dir: Path
    run_key: str
    device: str
    started_at: str


@dataclass(frozen=True)
class ImportOutcome:
    """가져오기 결과. problems 가 있으면 거부(1)나 사용 오류(3)이고 아무것도 쓰지 않았다."""

    exit_code: int
    problems: tuple[Problem, ...] = ()
    result: BuildResult | None = None
    kit: KitRecord | None = None
    build_result_id: str = ""
    status: str = ""
    copy: Path | None = None


def _refused(code: int, message: str, next_step: str = RETRY_IMPORT) -> ImportOutcome:
    return ImportOutcome(code, (Problem(message, next_step),))


def _read_result(path: Path) -> BuildResult | ImportOutcome:
    fix = "build.ps1 이 남긴 build-result.json 경로로 sf evidence --import"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return _refused(EXIT_PREREQUISITE, f"빌드 결과 파일이 없습니다: {path}", fix)
    except (OSError, ValueError) as exc:
        return _refused(EXIT_PREREQUISITE, f"JSON 으로 읽지 못했습니다: {path} ({exc})", fix)
    try:
        return parse_build_result(data)
    except BuildResultError as exc:
        return _refused(EXIT_PREREQUISITE, f"{path.name} 형식이 다릅니다 — {exc.field}: "
                        f"{exc.expected}", fix)  # fmt: skip


def _kit_for(
    repo: ReleaseRepository, request: ImportRequest, result: BuildResult
) -> KitRecord | ImportOutcome:
    """BR-19: 묶음 방식 결과이고, 이 프로젝트의 것이며, 공장 DB 의 묶음·커밋과 맞아야 한다."""
    if result.kit_sha256 is None:
        return _refused(EXIT_REFUSED, "저장소 방식 결과(kit_sha256 null)는 받지 않습니다 — "
                        "묶음 폴더에서 build.ps1 -Kit 로 빌드한 결과만 받습니다")  # fmt: skip
    if result.project != request.project:
        return _refused(EXIT_REFUSED, f"다른 프로젝트의 빌드 결과입니다: {result.project} "
                        f"(이 프로젝트 {request.project})")  # fmt: skip
    package_id = repo.package_id(request.project)
    if package_id is None:
        return _refused(
            EXIT_PREREQUISITE, "공장 DB 에 이 프로젝트가 없습니다", "sf check 후 sf plan"
        )
    kit = repo.kit_by_sha(package_id, result.kit_sha256)
    if kit is None:
        return _refused(EXIT_REFUSED, f"묶음 해시 불일치 — {result.kit_sha256[:12]} 가 공장 DB "
                        "build_kit 에 없음")  # fmt: skip
    if result.commit != kit.commit:
        return _refused(EXIT_REFUSED, f"커밋이 묶음의 릴리스와 다릅니다: {result.commit} "
                        f"(릴리스 {kit.version} 는 {kit.commit[:12]})")  # fmt: skip
    if not accepts_another_result(repo.build_verdicts(kit.id)):
        return _refused(EXIT_REFUSED, f"이 묶음의 통과한 빌드 결과를 이미 가져왔습니다 "
                        f"(릴리스 {kit.version} · {kit.status})",
                        "새로 빌드하려면 sf build-kit 으로 새 묶음을 만든다")  # fmt: skip
    return kit


def import_build_result(
    repo: ReleaseRepository, request: ImportRequest, clock: Callable[[], datetime]
) -> ImportOutcome:
    """build-result.json 을 검사해 기록한다. 0 통과 결과, 1 실패 결과·거부(BR-19), 3 형식 오류."""
    result = _read_result(request.path)
    if isinstance(result, ImportOutcome):
        return result
    kit = _kit_for(repo, request, result)
    if isinstance(kit, ImportOutcome):
        return kit
    request.copy_dir.mkdir(parents=True, exist_ok=True)
    copy = request.copy_dir / RESULT_COPY
    shutil.copyfile(request.path, copy)
    status = release_status_after(result.verdict)
    record = BuildImport(kit, result, request.run_key, request.device, request.started_at,
                         clock().isoformat(), str(copy), status, smoke_verdict(result))  # fmt: skip
    try:
        with repo.transaction():
            build_result_id = repo.add_build_import(record)
    except BaseException:
        copy.unlink(missing_ok=True)
        raise
    code = 0 if result.verdict == "pass" else EXIT_REFUSED
    return ImportOutcome(code, (), result, kit, build_result_id, status, copy)
