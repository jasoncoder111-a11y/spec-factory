"""T-09 시범 패키지(T-06, pilot/equipment-loan/docs)가 명세 점검을 위반 0으로 통과한다.

관련: T-09, T-06, F-04, AC-04.1, R-01~R-09.
읽기 전용: 시범 패키지 파일은 고치지 않는다. 실패하면 위반 목록이 assert 메시지에 나온다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from sf.spec.domain import DOCUMENT_KINDS, check_package

PILOT_DOCS = Path(__file__).resolve().parents[1] / "pilot" / "equipment-loan" / "docs"


@pytest.fixture
def pilot_docs() -> dict[str, str]:
    return {name: (PILOT_DOCS / name).read_text(encoding="utf-8") for name in DOCUMENT_KINDS}


def test_pilot_package_has_eight_documents(pilot_docs: dict[str, str]) -> None:
    """T-09, T-06: 시범 패키지에 문서 8종이 모두 있다."""
    assert len(pilot_docs) == 8


def test_pilot_package_passes_check_with_zero_violations(pilot_docs: dict[str, str]) -> None:
    """T-09, T-06, AC-04.1: 시범 패키지는 R-01~R-09 위반 0 이다."""
    report = check_package(pilot_docs)
    listing = "\n".join(
        f"{v.rule} {v.file}:{v.line} {v.ref} {v.message}" for v in report.violations
    )
    assert report.violations == [], f"위반 {len(report.violations)}건\n{listing}"
    assert report.rules_passed == [f"R-0{n}" for n in range(1, 10)]


def test_pilot_package_check_is_deterministic(pilot_docs: dict[str, str]) -> None:
    """T-09, AC-04.3: 같은 시범 패키지는 몇 번을 점검해도 같은 결과."""
    assert check_package(pilot_docs) == check_package(dict(reversed(list(pilot_docs.items()))))
