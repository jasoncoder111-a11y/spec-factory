"""반입 묶음 재료: 빌드 묶음 release/ 폴더에 넣는 글과 고지 목록 검사 (T-28, F-17, 7-cli-spec §5).

모두 순수 함수다. 고지 파일과 정보 화면은 같은 원본 packaging/notices.json 을 쓴다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sf.release.domain import Component, normalize_name, summary

KIT_SUMMARY_SCHEMA = "sf.kit-summary.v1"
_RULE = "=" * 78
_UNSAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._+-]")


@dataclass(frozen=True)
class KitIdentity:
    """묶음이 무엇인지: 고지 머리·설명서·증거 요약에 함께 쓰는 값."""

    project: str
    version: str
    commit: str
    python: str


def missing_notices(
    components: Iterable[Component], notices: Iterable[Mapping[str, str]]
) -> list[str]:
    """고지 목록에 없는 실행용 wheel 의 `이름 버전` (이름은 정규화해 비교, 버전은 같아야 함)."""
    listed = {(normalize_name(n["name"]), n["version"]) for n in notices}
    return [f"{c.name} {c.version}" for c in components
            if c.source == "wheel" and c.use == "runtime"
            and (normalize_name(c.name), c.version) not in listed]  # fmt: skip


def notices_text(kit: KitIdentity, notices: Sequence[Mapping[str, str]]) -> str:
    """THIRD_PARTY_NOTICES.txt: 머리, notices.json 순서의 목록, 항목별 전문."""
    lines = [f"{kit.project} {kit.version} 오픈소스 고지", f"커밋 {kit.commit}",
             f"항목 {len(notices)}개", ""]  # fmt: skip
    lines += [f"{n['name']} {n['version']} {n['license']}" for n in notices]
    for n in notices:
        lines += ["", _RULE, f"{n['name']} {n['version']} ({n['license']})", _RULE, "",
                  n["text"].strip("\n")]  # fmt: skip
    return "\n".join(lines) + "\n"


def license_files(notices: Iterable[Mapping[str, str]]) -> dict[str, str]:
    """licenses/ 의 파일 이름 → 전문. 못 쓰는 글자는 `_`.

    Windows 는 대소문자를 가리지 않으므로 그렇게 보아 겹치는 이름에는 번호를 붙인다.
    """
    found: dict[str, str] = {}
    taken: set[str] = set()
    for n in notices:
        stem = _UNSAFE_NAME_RE.sub("_", f"{n['name']}-{n['version']}")
        name, number = f"{stem}.txt", 2
        while name.lower() in taken:
            name, number = f"{stem}-{number}.txt", number + 1
        taken.add(name.lower())
        found[name] = n["text"].strip("\n") + "\n"
    return found


def readme_text(template: str, kit: KitIdentity) -> str:
    """설명서 틀의 자리표시자를 채운다. 모르는 `@...@` 는 그대로 둔다."""
    values = {"@PROJECT@": kit.project, "@VERSION@": kit.version, "@COMMIT@": kit.commit,
              "@PYTHON@": kit.python}  # fmt: skip
    return re.sub("|".join(values), lambda m: values[m.group()], template)


def approved_exceptions(
    components: Iterable[Component], exceptions: Iterable[Mapping[str, object]]
) -> list[dict[str, str]]:
    """이 묶음의 구성에 쓰인 예외 중 승인자·승인일이 채워진 것 (BR-28)."""
    names = {normalize_name(c.name) for c in components}
    found = []
    for row in exceptions:
        name = str(row.get("package") or "")
        by, on = (str(row.get(k) or "").strip() for k in ("approved_by", "approved_on"))
        if by and on and normalize_name(name) in names:
            found.append({"name": name, "license": str(row.get("license") or ""),
                          "approved_by": by, "approved_on": on})  # fmt: skip
    return found


def kit_summary(
    kit: KitIdentity,
    created_at: str,
    evidence: Mapping[str, Sequence[Mapping[str, Any]]],
    components: Sequence[Component],
    exceptions: Iterable[Mapping[str, object]],
) -> dict[str, Any]:
    """evidence-summary.json 본문. evidence 는 공장 DB 에서 읽은 approvals·gates."""
    return {
        "schema": KIT_SUMMARY_SCHEMA,
        "project": kit.project,
        "version": kit.version,
        "commit": kit.commit,
        "python": kit.python,
        "created_at": created_at,
        "approvals": list(evidence["approvals"]),
        "gates": list(evidence["gates"]),
        "licenses": {
            "summary": summary(components),
            "exceptions": approved_exceptions(components, exceptions),
        },
    }
