"""릴리스 컨텍스트 도메인: 엔터티·값 객체·업무 규칙 (아키텍처 §3.2).

T-26: 빌드 묶음 (F-15, AC-15.6, BR-17, BR-18, BR-28, NFR-08). 선행 조건(HEAD 의 유효한 final 승인,
설정 x.y.z), 라이선스 판정(메타데이터 → 허용 목록 예외로 다시 판정), 종료 코드, 해시 목록,
간접 의존성 검사.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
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


# ---------------------------------------------------------------- 라이선스 판정 (BR-28)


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

    조건부일 때만 승인자(두 칸 채운 예외)를 적는다.
    """
    source, use = kind
    matched = _matching(name, exceptions)
    license_name, original = found_license, None
    if matched:
        license_name, original = str(matched[0].get("license") or ""), found_license
    verdict: Verdict = classify_license(license_name)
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
