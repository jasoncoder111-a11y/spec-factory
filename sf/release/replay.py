"""재현 실행 유스케이스 (T-32, F-11, AC-11.1~11.2, 7-cli-spec §5).

납품 당시 판정은 증거 묶음(evidence/<RUN-ID>/)에서 읽는다. 증거 묶음은 저장소에 커밋되므로
공장 DB 가 없는 다른 장비에서도 견줄 수 있다.
순서: 납품 기록 찾기(종료 3) → 해시 대조(1) → 선행 조건(3) → 관문 다시 돌리기 → 비교(0·1).
비교까지 가야 run(kind=replay) 이 남는다. gate_result 는 쓰지 않는다. 승인과 증거 묶음이 그 커밋의
마지막 관문 기록을 읽으므로, 재현 결과가 섞이면 안 된다.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn

from sf.release.domain import EXIT_PREREQUISITE, SMOKE_CHECK, SUMS_FILE, listed_hashes
from sf.release.evidence import EXIT_BROKEN, PACK_DIR
from sf.release.formats import yaml_values
from sf.release.ports import (
    GateCheckRow,
    GateRecord,
    ReplayGates,
    ReplayRepository,
    ReplaySource,
)

CHECKS_JSON = "analysis/checks.json"
REPRODUCTION = "reproduction.yaml"
E2E_GATE = "e2e"
EXIT_SAME, EXIT_DIFFERENT = 0, 1


@dataclass(frozen=True)
class ReplayPorts:
    repo: ReplayRepository
    source: ReplaySource
    gates: ReplayGates


@dataclass(frozen=True)
class ReplayRequest:
    """gate 가 None 이면 납품 기록의 관문을 모두 돌린다. out_dir 은 .sf/runs/<RUN-ID>/replay."""

    project: str
    root: Path
    version: str
    gate: str | None
    run_key: str
    device: str
    out_dir: Path


@dataclass(frozen=True)
class Delivery:
    """증거 묶음에 남은 납품 당시 기록."""

    folder: Path
    version: str
    commit: str
    sha256: str
    known: bool  # 공장 DB 에도 이 묶음의 해시가 있어 맞춰 봤다
    gates: tuple[GateRecord, ...]


@dataclass(frozen=True)
class Comparison:
    """검사 하나의 납품 당시와 지금. replayed 가 None 이면 이 장비에서 다시 돌리지 않았다."""

    gate: str
    delivered: GateCheckRow
    replayed: GateCheckRow | None

    @property
    def same(self) -> bool | None:
        return None if self.replayed is None else self.replayed.verdict == self.delivered.verdict


@dataclass(frozen=True)
class ReplayOutcome:
    """결과. message 가 있으면 비교하지 못하고 멈춘 것이다."""

    exit_code: int
    message: str = ""
    next_step: str = ""
    detail: tuple[str, ...] = ()
    delivery: Delivery | None = None
    comparisons: tuple[Comparison, ...] = ()


class _Stopped(Exception):
    def __init__(self, outcome: ReplayOutcome) -> None:
        super().__init__(outcome.message)
        self.outcome = outcome


def _stop(code: int, message: str, next_step: str, detail: Sequence[str] = ()) -> NoReturn:
    raise _Stopped(ReplayOutcome(code, message, next_step, tuple(detail)))


# ------------------------------------------------------------------ 납품 기록


def _facts(path: Path) -> dict[str, Any]:
    try:
        return yaml_values(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        _stop(EXIT_BROKEN, f"증거 묶음의 재현 정보를 읽지 못했습니다: {path}",
              "증거 묶음을 만든 그대로 되돌린 뒤 sf replay <버전>", [str(exc)])  # fmt: skip


def _find_pack(request: ReplayRequest) -> tuple[Path, str]:
    """그 버전의 증거 묶음 폴더와 납품 커밋."""
    packs = {path.parent: _facts(path)
             for path in sorted((request.root / PACK_DIR).glob(f"*/{REPRODUCTION}"))}  # fmt: skip
    found = [folder for folder, facts in packs.items() if facts.get("version") == request.version]
    if not found:
        versions = sorted({str(facts.get("version")) for facts in packs.values()})
        _stop(EXIT_PREREQUISITE, f"릴리스 {request.version} 의 증거 묶음이 {PACK_DIR}/ 에 없습니다",
              "증거 묶음이 있는 릴리스 버전으로 sf replay <버전> (없으면 먼저 sf evidence)",
              [f"있는 버전: {', '.join(versions)}"] if versions else [])  # fmt: skip
    if len(found) > 1:
        _stop(EXIT_PREREQUISITE, f"릴리스 {request.version} 의 증거 묶음이 여러 개입니다",
              f"납품한 것만 {PACK_DIR}/ 에 두고 sf replay {request.version}",
              [f"{PACK_DIR}/{folder.name}" for folder in found])  # fmt: skip
    return found[0], str(packs[found[0]].get("commit"))


def _known_sha(ports: ReplayPorts, request: ReplayRequest) -> str | None:
    package_id = ports.repo.package_id(request.project)
    record = None if package_id is None else ports.repo.pack(package_id, request.version)
    return None if record is None else record.sha256


def _verified_sums(ports: ReplayPorts, request: ReplayRequest, folder: Path) -> tuple[str, bool]:
    """(SHA256SUMS 의 해시, 공장 DB 와 맞춰 봤는가). 읽을 파일이 목록·공장 DB 와 다르면 1."""
    back = f"증거 묶음을 만든 그대로 되돌린 뒤 sf replay {request.version}"
    names = (SUMS_FILE, CHECKS_JSON, REPRODUCTION)
    missing = [name for name in names if not (folder / name).is_file()]
    if missing:
        _stop(EXIT_PREREQUISITE, f"증거 묶음의 파일이 없습니다: {folder}", back, missing)
    sums, *files = ((folder / name).read_bytes() for name in names)
    listed = listed_hashes(sums)
    wrong = [name for name, data in zip(names[1:], files, strict=True)
             if listed.get(name) != hashlib.sha256(data).hexdigest()]  # fmt: skip
    if wrong:
        _stop(
            EXIT_BROKEN, f"증거 묶음 파일의 해시가 {SUMS_FILE} 와 다릅니다: {folder}", back, wrong
        )
    sha, known = hashlib.sha256(sums).hexdigest(), _known_sha(ports, request)
    if known is not None and known != sha:
        _stop(EXIT_BROKEN, f"증거 묶음 {SUMS_FILE} 의 해시가 공장 DB 와 다릅니다: {folder}", back)
    return sha, known is not None


def _recorded_check(body: dict[str, Any]) -> GateCheckRow:
    return GateCheckRow(body["no"], body["name"], body["tool"], body["tool_version"],
                        body["verdict"], body["metric"], body["file"] or "")  # fmt: skip


def _recorded_gates(folder: Path) -> tuple[GateRecord, ...]:
    bodies = json.loads((folder / CHECKS_JSON).read_text(encoding="utf-8"))
    return tuple(
        GateRecord(b["gate"], b["run"], b["commit"], b["finished_at"],
                   tuple(_recorded_check(c) for c in b["checks"]))
        for b in bodies
    )  # fmt: skip


def _replayable(gate: GateRecord) -> tuple[int, ...]:
    """이 장비에서 다시 돌릴 수 있는 검사. 패키지 실행 시험(17)은 Windows 패키지가 있어야 한다."""
    return tuple(c.no for c in gate.checks if c.no != SMOKE_CHECK)


def _delivery(ports: ReplayPorts, request: ReplayRequest) -> Delivery:
    folder, commit = _find_pack(request)
    sha256, known = _verified_sums(ports, request, folder)
    gates = tuple(g for g in _recorded_gates(folder)
                  if request.gate in (None, g.gate) and _replayable(g))  # fmt: skip
    if not gates:
        _stop(EXIT_PREREQUISITE, f"증거 묶음에 견줄 {request.gate or '관문'} 판정이 없습니다",
              f"증거 묶음에 있는 관문으로 sf replay {request.version}",
              ["이슈 관문은 이슈마다 다른 커밋에서 돌아 납품 커밋의 판정이 없습니다"]
              if request.gate == "issue" else [])  # fmt: skip
    if not ports.source.has_commit(commit):
        _stop(EXIT_PREREQUISITE, f"납품 커밋 {commit[:12]} 을 git 에서 찾을 수 없습니다",
              f"그 커밋이 있는 저장소에서 sf replay {request.version}")  # fmt: skip
    return Delivery(folder, request.version, commit, sha256, known, gates)


# ------------------------------------------------------------------ 다시 돌리기와 비교


def _run_gates(ports: ReplayPorts, request: ReplayRequest, delivery: Delivery, src: Path
               ) -> tuple[Comparison, ...]:  # fmt: skip
    """도구 검사는 번호마다 한 번만 돌려 backend 와 build 의 기록에 함께 견준다."""
    numbers = {n for g in delivery.gates if g.gate != E2E_GATE for n in _replayable(g)}
    static = {}
    if numbers:
        rows = ports.gates.static_checks(src, request.out_dir / "checks", sorted(numbers))
        static = {row.no: row for row in rows}
    e2e = {}
    if any(g.gate == E2E_GATE for g in delivery.gates):
        e2e = {row.no: row for row in ports.gates.e2e(src, request.out_dir / E2E_GATE)}
    return tuple(Comparison(g.gate, check, (e2e if g.gate == E2E_GATE else static).get(check.no))
                 for g in delivery.gates for check in g.checks)  # fmt: skip


def _replay(ports: ReplayPorts, request: ReplayRequest, clock: Callable[[], datetime],
            src: Path) -> ReplayOutcome:  # fmt: skip
    delivery = _delivery(ports, request)
    ports.source.checkout(src, delivery.commit)
    problems = ports.gates.problems(src, any(g.gate == E2E_GATE for g in delivery.gates))
    if problems:
        _stop(EXIT_PREREQUISITE, "이 장비에서 관문을 돌릴 준비가 되지 않았습니다",
              f"위의 것을 갖춘 뒤 sf replay {request.version}", problems)  # fmt: skip
    run_id = ports.repo.start_replay_run(request.run_key, request.device, delivery.commit,
                                         clock().isoformat())  # fmt: skip
    comparisons = _run_gates(ports, request, delivery, src)
    different = any(c.same is False for c in comparisons)
    ports.repo.finish_run(run_id, clock().isoformat(), "fail" if different else "pass")
    return ReplayOutcome(EXIT_DIFFERENT if different else EXIT_SAME, delivery=delivery,
                         comparisons=comparisons)  # fmt: skip


def replay_release(ports: ReplayPorts, request: ReplayRequest, clock: Callable[[], datetime]
                   ) -> ReplayOutcome:  # fmt: skip
    """납품 커밋의 관문을 다시 돌려 비교한다. 0 동일, 1 차이·바뀐 납품 기록, 3 선행 조건."""
    with tempfile.TemporaryDirectory(prefix="sf-replay-") as folder:
        try:
            return _replay(ports, request, clock, Path(folder) / "src")
        except _Stopped as stopped:
            return stopped.outcome
