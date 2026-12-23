"""릴리스 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-26: 빌드 묶음 (F-15, AC-15.6, BR-17, BR-18, BR-28, NFR-08). 선행 조건(HEAD 의 유효한 final 승인,
설정 x.y.z), 라이선스 판정(메타데이터 → 허용 목록 예외로 다시 판정), 종료 코드, 해시 목록,
간접 의존성 검사.
T-27: 빌드 결과 가져오기 (AC-15.5, BR-19, 7-cli-spec §5 build-result.json). 파일 형식 검사,
릴리스 상태 전이(통과 ready, 실패 build_failed), 같은 묶음의 결과를 받을지.
T-28: build-result.json v2 의 반입 묶음 필드(bundle·bundle_sha256, F-17).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from sf.licenses import classify_license
from sf.release.markers import evaluate_marker

Verdict = Literal["allowed", "conditional", "unknown", "forbidden"]
Source = Literal["wheel", "static_asset", "font", "generated_code"]
Use = Literal["runtime", "build", "gate"]
VERDICTS: tuple[Verdict, ...] = ("allowed", "conditional", "unknown", "forbidden")
SUMS_FILE = "SHA256SUMS"
OWN_CODE_LICENSE = "자체 코드"
EXIT_FORBIDDEN = 1
EXIT_NEEDS_HUMAN = 2
EXIT_PREREQUISITE = 3
_LICENSE_TEXT_MAX = 80
_EXACT_VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
_REQUIRES_NAME_RE = re.compile(r"^\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")
_UNKNOWN_VALUES = frozenset({"", "UNKNOWN"})


@dataclass(frozen=True)
class Component:
    """판정한 구성 하나 (ERD sbom_component, sbom.json).

    license 는 판정에 쓴 라이선스(DB license 칸), metadata_license 는 예외로 바뀌었을 때
    메타데이터가 말한 원래 라이선스(아니면 None). approved_by 는 승인된 조건부의 승인자.
    """

    name: str
    version: str
    license: str
    source: Source
    use: Use | None
    verdict: Verdict
    approved_by: str | None = None
    metadata_license: str | None = None


def normalize_name(name: str) -> str:
    """패키지 이름 정규화: 소문자, `_`·`.`(이어진 것 포함)은 `-`."""
    return re.sub(r"[-_.]+", "-", name).lower()


def python_installer_name(version: str) -> str:
    return f"python-{version}-amd64.exe"


def python_installer_url(version: str) -> str:
    return f"https://www.python.org/ftp/python/{version}/{python_installer_name(version)}"


def is_exact_version(text: str) -> bool:
    """정확한 x.y.z 꼴 (sf.toml [build] python, 릴리스 버전)."""
    return _EXACT_VERSION_RE.fullmatch(text) is not None


# ---------------------------------------------------------------- METADATA


def metadata_fields(text: str) -> list[tuple[str, str]]:
    """METADATA 머리(첫 빈 줄 앞)의 (이름, 값). 공백으로 시작하는 줄은 앞 값에 줄바꿈으로 잇는다."""
    fields: list[tuple[str, str]] = []
    for line in text.split("\n\n", 1)[0].splitlines():
        if line[:1] in (" ", "\t") and fields:
            key, value = fields[-1]
            fields[-1] = (key, f"{value}\n{line.strip()}")
        elif ":" in line:
            key, value = line.split(":", 1)
            fields.append((key.strip(), value.strip()))
    return fields


def _first(fields: Sequence[tuple[str, str]], key: str) -> str | None:
    return next((v for k, v in fields if k.lower() == key.lower()), None)


def _usable_license(value: str | None) -> str | None:
    if value is None or value.strip().upper() in _UNKNOWN_VALUES:
        return None
    if "\n" in value.strip() or len(value.strip()) > _LICENSE_TEXT_MAX:
        return None  # 긴 전문은 이름이 아니다 (설계 §3.1)
    return value.strip()


def license_from_metadata(text: str) -> str:
    """License-Expression → License(빈 값·UNKNOWN·긴 전문 제외) → License 분류자들(AND) → ""."""
    fields = metadata_fields(text)
    expression = _usable_license(_first(fields, "License-Expression"))
    if expression:
        return expression
    plain = _usable_license(_first(fields, "License"))
    if plain:
        return plain
    classifiers = [v.split("::")[-1].strip() for k, v in fields
                   if k.lower() == "classifier" and v.startswith("License ::")]  # fmt: skip
    return " AND ".join(classifiers)


def requires_dist(text: str) -> list[str]:
    """METADATA 머리의 Requires-Dist 값들."""
    return [v for k, v in metadata_fields(text) if k.lower() == "requires-dist"]


# python -m venv 가 만든 가상환경에 처음부터 들어 있는 것. 빌드 PC 의 오프라인 설치에서도 이미 있다.
VENV_PROVIDED = frozenset({"pip"})


def missing_dependencies(
    requires: Iterable[str], present: Collection[str], python: str
) -> list[str]:
    """Windows 대상(extra "")에서 필요한데 present 에도 가상환경 기본(pip)에도 없는 이름 (BR-18).

    버전 범위·extras 대괄호는 보지 않는다. 표지가 깨져 있으면 MarkerError.
    """
    missing: set[str] = set()
    provided = set(present) | VENV_PROVIDED
    for line in requires:
        spec, _, marker = line.partition(";")
        match = _REQUIRES_NAME_RE.match(spec)
        if match is None:
            continue
        if marker.strip() and not evaluate_marker(marker.strip(), python):
            continue
        name = normalize_name(match.group(1))
        if name not in provided:
            missing.add(name)
    return sorted(missing)


def shipped_uses(
    uses: Mapping[str, Use], requires: Mapping[str, Sequence[str]], python: str
) -> dict[str, Use]:
    """요구 파일의 쓰임에서, 실행용이 거쳐서라도 요구하는 것을 모두 runtime 으로 바로잡는다 (T-30).

    도구의 GPL 은 조건부라서, 납품물이 쓰는 것을 도구 요구 파일에만 적어 금지를 피할 수 없게 한다.
    이름은 모두 정규화한 것, requires 는 wheel 이름 → Requires-Dist 줄들.
    """
    found = dict(uses)
    waiting = [name for name, use in uses.items() if use == "runtime"]
    seen: set[str] = set()
    while waiting:
        name = waiting.pop()
        if name in seen:
            continue
        seen.add(name)
        found[name] = "runtime"
        waiting += missing_dependencies(requires.get(name, ()), (), python)
    return found


# ---------------------------------------------------------------- 라이선스 판정 (BR-28)

TOOL_USES: frozenset[Use | None] = frozenset({"build", "gate"})


def _matching(
    package: str, exceptions: Iterable[Mapping[str, object]]
) -> list[Mapping[str, object]]:
    wanted = normalize_name(package)
    return [
        e
        for e in exceptions
        if isinstance(e.get("package"), str) and normalize_name(str(e["package"])) == wanted
    ]


def _filled(row: Mapping[str, object], key: str) -> bool:
    return bool(str(row.get(key) or "").strip())


def exception_approver(package: str, exceptions: Iterable[Mapping[str, object]]) -> str | None:
    """package 가 같고 approved_by·approved_on 이 모두 채워진 첫 예외의 승인자. 없으면 None."""
    for row in _matching(package, exceptions):
        if _filled(row, "approved_by") and _filled(row, "approved_on"):
            return str(row["approved_by"]).strip()
    return None


def judge_component(
    name: str,
    version: str,
    found_license: str,
    kind: tuple[Source, Use | None],
    exceptions: Sequence[Mapping[str, object]],
) -> Component:
    """구성 하나를 판정한다. package 가 같은 예외가 있으면 그 license 로 다시 판정한다(설계 §3.1).

    조건부일 때만 승인자(두 칸 채운 예외)를 적는다. 쓰임이 도구(build·gate)면 GPL 은 조건부다.
    쓰임을 모르면(None) 납품물처럼 엄하게 본다.
    """
    source, use = kind
    matched = _matching(name, exceptions)
    license_name, original = found_license, None
    if matched:
        license_name, original = str(matched[0].get("license") or ""), found_license
    verdict: Verdict = classify_license(license_name, tool=use in TOOL_USES)
    approver = exception_approver(name, exceptions) if verdict == "conditional" else None
    return Component(name, version, license_name, source, use, verdict, approver, original)


def judge_wheel(
    name: str,
    version: str,
    metadata_license: str,
    use: Use | None,
    exceptions: Sequence[Mapping[str, object]],
) -> Component:
    """wheel 하나의 판정 (source=wheel)."""
    return judge_component(name, version, metadata_license, ("wheel", use), exceptions)


def notice_source(license_name: str) -> Source:
    """notices.json 의 wheel 이 아닌 항목: 글꼴(OFL)은 font, 나머지는 static_asset."""
    return "font" if "OFL" in license_name.upper() else "static_asset"


def own_code(project: str, version: str) -> Component:
    """생성 코드 1행: 프로젝트 자신, "자체 코드", allowed."""
    return Component(project, version, OWN_CODE_LICENSE, "generated_code", "runtime", "allowed")


def kit_exit_code(components: Iterable[Component]) -> int:
    """금지 1 > 불명 2 > 승인 없는 조건부 2 > 0 (BR-28)."""
    items = list(components)
    if any(c.verdict == "forbidden" for c in items):
        return EXIT_FORBIDDEN
    if any(c.verdict == "unknown" for c in items):
        return EXIT_NEEDS_HUMAN
    if any(c.verdict == "conditional" and c.approved_by is None for c in items):
        return EXIT_NEEDS_HUMAN
    return 0


def summary(components: Iterable[Component]) -> dict[str, int]:
    """판정별 개수와 승인된 조건부 수."""
    items = list(components)
    counts = {v: sum(1 for c in items if c.verdict == v) for v in VERDICTS}
    approved = sum(1 for c in items if c.verdict == "conditional" and c.approved_by)
    return {"allowed": counts["allowed"], "conditional": counts["conditional"],
            "approved": approved, "unknown": counts["unknown"],
            "forbidden": counts["forbidden"]}  # fmt: skip


def problem_components(components: Iterable[Component]) -> list[Component]:
    """멈춘 까닭이 되는 구성: 금지·불명·승인 없는 조건부."""
    return [c for c in components
            if c.verdict in ("forbidden", "unknown")
            or (c.verdict == "conditional" and c.approved_by is None)]  # fmt: skip


# ---------------------------------------------------------------- 해시 목록·lock (BR-18)


def sha256sums_text(hashes: Mapping[str, str]) -> str:
    """`<sha256>  <경로>` 줄들. 슬래시 경로, 경로순, SHA256SUMS 자신은 뺀다."""
    rows = sorted((path.replace("\\", "/"), digest) for path, digest in hashes.items())
    return "".join(f"{digest}  {path}\n" for path, digest in rows if path != SUMS_FILE)


def listed_hashes(sums: bytes) -> dict[str, str]:
    """`<sha256>  <경로>` 줄들 → 경로: 해시."""
    rows = (line.split("  ", 1) for line in sums.decode("utf-8-sig").splitlines() if line)
    return {row[1]: row[0] for row in rows if len(row) == 2}


def lock_text(wheels: Sequence[tuple[str, str, str]]) -> str:
    """(이름, 버전, sha256) → `이름==버전 --hash=sha256:<해시>` 줄들, 이름(소문자) 순."""
    rows = sorted(wheels, key=lambda w: (w[0].lower(), w[1]))
    return "".join(f"{name}=={version} --hash=sha256:{digest}\n" for name, version, digest in rows)


# ---------------------------------------------------------------- final 승인 (BR-17)


class FinalDecision(Protocol):
    """final 승인 판정에 필요한 승인 기록의 값."""

    @property
    def decision(self) -> str: ...

    @property
    def invalidated_at(self) -> str | None: ...


FinalState = Literal["valid", "none", "invalid", "rejected"]
REAPPROVE_FINAL = "sf gate e2e 후 sf approve final"
_FINAL_MESSAGES: dict[FinalState, str] = {
    "none": "대상 커밋(HEAD)에 final 승인이 없습니다 (BR-17)",
    "invalid": "대상 커밋(HEAD)의 final 승인이 무효가 되었습니다 (BR-17)",
    "rejected": "대상 커밋(HEAD)의 마지막 final 결정이 반려입니다 (BR-17)",
}


def final_state[A: FinalDecision](decisions: Sequence[A]) -> tuple[FinalState, A | None]:
    """HEAD 커밋에 대한 final 결정들(시간순)에서 마지막 결정이 무효 아닌 승인이면 valid."""
    if not decisions:
        return "none", None
    last = decisions[-1]
    if last.decision != "approved":
        return "rejected", None
    if last.invalidated_at is not None:
        return "invalid", None
    return "valid", last


def final_message(state: FinalState) -> str:
    return _FINAL_MESSAGES.get(state, "")


# ---------------------------------------------------------------- 빌드 결과 (T-27, BR-19)

BUILD_RESULT_SCHEMA = "sf.build-result.v2"
BuildVerdict = Literal["pass", "fail"]
CheckVerdict = Literal["pass", "fail", "skipped"]
SMOKE_CHECK = 17
BUILD_RESULT_FIELDS = (
    "schema", "project", "kit_sha256", "commit", "built_at", "python", "pyinstaller",
    "package_sha256", "checks", "network", "memo", "verdict", "failed_step",
    "bundle", "bundle_sha256", "bundle_sums",
)  # fmt: skip
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_BUILD_VERDICTS: tuple[BuildVerdict, ...] = ("pass", "fail")
_CHECK_VERDICTS: tuple[CheckVerdict, ...] = ("pass", "fail", "skipped")


class BuildResultError(Exception):
    """build-result.json 형식 오류. field 는 걸린 필드 이름 (명령에서는 종료 3)."""

    def __init__(self, field: str, expected: str) -> None:
        super().__init__(f"{field}: {expected}")
        self.field = field
        self.expected = expected


@dataclass(frozen=True)
class BuildCheck:
    """build-result.json 의 검사 하나 (PRD §7.2 번호)."""

    no: int
    name: str
    verdict: CheckVerdict
    note: str


@dataclass(frozen=True)
class BuildResult:
    """검사를 지난 build-result.json (sf.build-result.v2)."""

    project: str
    kit_sha256: str | None
    commit: str | None
    built_at: str
    python: str | None
    pyinstaller: str | None
    package_sha256: str | None
    checks: tuple[BuildCheck, ...]
    network_verdict: str
    network_blocked: int
    memo: str | None
    verdict: BuildVerdict
    failed_step: str | None
    bundle: str | None  # 반입 묶음 폴더 이름 (T-28)
    bundle_sha256: str | None  # 반입 묶음 SHA256SUMS.txt 의 해시, 소문자
    bundle_sums: str | None  # 그 파일의 글(BOM 뺀 것, T-29)


def _optional_text(data: Mapping[str, object], key: str) -> str | None:
    value = data[key]
    if value is None or isinstance(value, str):
        return value
    raise BuildResultError(key, "문자열 또는 null")


def _text(data: Mapping[str, object], key: str) -> str:
    value = data[key]
    if isinstance(value, str) and value:
        return value
    raise BuildResultError(key, "빈 값이 아닌 문자열")


def _sha(data: Mapping[str, object], key: str) -> str | None:
    value = data[key]
    if value is None or (isinstance(value, str) and _SHA256_RE.fullmatch(value)):
        return value
    raise BuildResultError(key, "64자 16진수(소문자) 또는 null")


def _choice[T: str](data: Mapping[str, object], key: str, allowed: Sequence[T]) -> T:
    value = data.get(key)
    for choice in allowed:
        if value == choice:
            return choice
    raise BuildResultError(key, " · ".join(allowed) + " 중 하나")


def _built_at(data: Mapping[str, object]) -> str:
    value = data["built_at"]
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise BuildResultError("built_at", "ISO 8601 시각, 시간대 포함")
    return str(value)


def _check(entry: object) -> BuildCheck:
    if not isinstance(entry, dict):
        raise BuildResultError("checks", "no·name·verdict·note 를 가진 객체 목록")
    no = entry.get("no")
    if isinstance(no, bool) or not isinstance(no, int) or not 1 <= no <= SMOKE_CHECK:
        raise BuildResultError("checks", f"검사 번호 no 는 1~{SMOKE_CHECK} 의 정수")
    name, note = entry.get("name"), entry.get("note")
    if not isinstance(name, str) or not name or not isinstance(note, str):
        raise BuildResultError("checks", f"검사 {no} 의 name·note 는 문자열")
    try:
        verdict = _choice(entry, "verdict", _CHECK_VERDICTS)
    except BuildResultError:
        raise BuildResultError(
            "checks", f"검사 {no} 의 verdict 는 pass · fail · skipped 중 하나"
        ) from None
    return BuildCheck(no, name, verdict, note)


def _checks(data: Mapping[str, object]) -> tuple[BuildCheck, ...]:
    value = data["checks"]
    if not isinstance(value, list):
        raise BuildResultError("checks", "no·name·verdict·note 를 가진 객체 목록")
    checks = tuple(_check(entry) for entry in value)
    numbers = [c.no for c in checks]
    if len(numbers) != len(set(numbers)):
        raise BuildResultError("checks", "같은 검사 번호가 두 번 나옴 (번호마다 한 항목)")
    return checks


def _network(data: Mapping[str, object]) -> tuple[str, int]:
    value = data["network"]
    blocked = value.get("blocked") if isinstance(value, dict) else None
    if (
        not isinstance(value, dict)
        or value.get("verdict") not in _CHECK_VERDICTS
        or isinstance(blocked, bool)
        or not isinstance(blocked, int)
        or blocked < 0
    ):
        raise BuildResultError("network", "verdict(pass·fail·skipped)·blocked(0 이상 정수) 객체")
    return str(value["verdict"]), blocked


def bundle_sums_bytes(text: str) -> bytes:
    """bundle_sums 글 → 반입 묶음 SHA256SUMS.txt 의 바이트 (build.ps1 은 BOM 을 붙인다)."""
    return text.encode("utf-8-sig")


def _bundle_sums(data: Mapping[str, object], sha: str | None) -> str | None:
    """반입 묶음 해시 목록의 글. bundle 과 함께 있거나 null 이고, 해시가 bundle_sha256 과 같다."""
    text = _optional_text(data, "bundle_sums")
    if bool(text) != (sha is not None):
        raise BuildResultError("bundle_sums", "bundle 이 있으면 문자열, 없으면 null")
    if text and hashlib.sha256(bundle_sums_bytes(text)).hexdigest() != sha:
        raise BuildResultError("bundle_sums", "bundle_sha256 과 해시가 같은 목록")
    return text


def _bundle(data: Mapping[str, object]) -> tuple[str | None, str | None, str | None]:
    """반입 묶음 이름, 해시(소문자), 해시 목록.

    함께 있거나 함께 null 이고, 통과한 묶음 방식 결과면 있어야 한다.
    """
    name, sha = _optional_text(data, "bundle"), data["bundle_sha256"]
    if sha is not None and not (isinstance(sha, str) and _SHA256_RE.fullmatch(sha.lower())):
        raise BuildResultError("bundle_sha256", "64자 16진수 또는 null")
    if bool(name) != (sha is not None):
        raise BuildResultError("bundle, bundle_sha256", "둘 다 있거나 둘 다 null")
    if name is None and data["verdict"] == "pass" and data["kit_sha256"] is not None:
        raise BuildResultError("bundle, bundle_sha256", "통과한 결과에는 반입 묶음이 있어야 함")
    digest = None if sha is None else str(sha).lower()
    return name, digest, _bundle_sums(data, digest)


def parse_build_result(data: object) -> BuildResult:
    """build-result.json 본문을 검사한다. 틀리면 BuildResultError(필드)."""
    if not isinstance(data, dict):
        raise BuildResultError("schema", "JSON 객체")
    if data.get("schema") != BUILD_RESULT_SCHEMA:
        raise BuildResultError("schema", f'"{BUILD_RESULT_SCHEMA}"')
    missing = [key for key in BUILD_RESULT_FIELDS if key not in data]
    if missing:
        raise BuildResultError(", ".join(missing), "필수 필드가 없음")
    kit_sha256 = _sha(data, "kit_sha256")
    commit = _optional_text(data, "commit")
    if kit_sha256 is not None and commit is None:
        raise BuildResultError("commit", "묶음 방식(kit_sha256 있음)이면 문자열")
    blocked = _network(data)
    return BuildResult(
        _text(data, "project"), kit_sha256, commit, _built_at(data),
        _optional_text(data, "python"), _optional_text(data, "pyinstaller"),
        _sha(data, "package_sha256"), _checks(data), blocked[0], blocked[1],
        _optional_text(data, "memo"), _choice(data, "verdict", _BUILD_VERDICTS),
        _optional_text(data, "failed_step"), *_bundle(data),
    )  # fmt: skip


def smoke_verdict(result: BuildResult) -> BuildVerdict | None:
    """검사 17(패키지 실행 시험)의 판정. 없거나 skipped 면 None (ERD build_result.smoke_verdict)."""
    for check in result.checks:
        if check.no == SMOKE_CHECK and check.verdict != "skipped":
            return check.verdict
    return None


def release_status_after(verdict: BuildVerdict) -> str:
    """가져온 결과 뒤 릴리스 상태 (BR-19): 통과면 반입 가능 ready, 실패면 build_failed."""
    return "ready" if verdict == "pass" else "build_failed"


def accepts_another_result(previous: Iterable[str]) -> bool:
    """같은 묶음의 결과를 더 받을지: 통과 결과가 있으면 받지 않는다 (실패 뒤 다시 빌드는 받음)."""
    return "pass" not in previous
