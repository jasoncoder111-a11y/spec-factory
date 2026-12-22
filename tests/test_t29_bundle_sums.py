"""T-29 build-result 의 `bundle_sums`: 가져오기 검사와 build.ps1.

관련: T-29, F-10, F-17, BR-19, SC-05.7, 7-cli-spec §5. 설계: sf-pilot/t29-design.md §0-3·§5.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 픽스처는 T-27·T-28 테스트의 것을 쓴다.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from tests import test_t27_evidence_import as t27
from tests.test_t27_evidence_import import (
    _FAILED_CHECKS,
    BUNDLE_SHA,
    BUNDLE_SUMS,
    _import,
    _nothing_recorded,
    _rows,
    _write_result,
)
from tests.test_t28_bundle_script import BUILD_PS1, _run_bundle, needs_pwsh

world = t27.world

BOM = b"\xef\xbb\xbf"


def _sha(text: str) -> str:
    return hashlib.sha256(BOM + text.encode()).hexdigest()


# ---------------------------------------------------------------- 가져오기


def test_import_accepts_bundle_sums_matching_bundle_sha(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, BR-19: sha256(BOM + bundle_sums) 이 bundle_sha256 이면 가져오고 복사본에 남는다."""
    assert _sha(BUNDLE_SUMS) == BUNDLE_SHA
    assert _import(_write_result(world), "--json") == 0
    data = json.loads(capsys.readouterr().out)["data"]
    copy = json.loads(Path(data["result_copy"]).read_text(encoding="utf-8"))
    assert copy["bundle_sums"] == BUNDLE_SUMS


def test_import_missing_bundle_sums_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §5: 필드가 없으면 3."""
    path = _write_result(world)
    body = json.loads(path.read_text(encoding="utf-8"))
    del body["bundle_sums"]
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    assert _import(path) == 3
    assert "bundle_sums" in capsys.readouterr().out
    _nothing_recorded(world)


@pytest.mark.parametrize("value", [5, ["a"], {"a": 1}, True])
def test_import_bundle_sums_of_wrong_type_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], value: Any
) -> None:
    """T-29, 설계 §5: 문자열이나 null 이 아니면 3."""
    assert _import(_write_result(world, bundle_sums=value)) == 3
    assert "bundle_sums" in capsys.readouterr().out
    _nothing_recorded(world)


@pytest.mark.parametrize(
    "text",
    [BUNDLE_SUMS + " ", BUNDLE_SUMS.replace("\n", "\r\n"), "", "\ufeff" + BUNDLE_SUMS],
    ids=["extra-space", "crlf", "empty", "bom-kept"],
)
def test_import_bundle_sums_hash_mismatch_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], text: str
) -> None:
    """T-29, BR-19: 글은 BOM 을 뺀 것. 해시가 bundle_sha256 과 다르면 3."""
    assert _import(_write_result(world, bundle_sums=text)) == 3
    assert "bundle_sums" in capsys.readouterr().out
    _nothing_recorded(world)


def test_import_bundle_without_sums_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §5: bundle 이 있는데 bundle_sums 가 null 이면 3."""
    assert _import(_write_result(world, bundle_sums=None)) == 3
    assert "bundle_sums" in capsys.readouterr().out
    _nothing_recorded(world)


def test_import_sums_without_bundle_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §5: bundle 이 null 인데 bundle_sums 만 있으면 3 (실패 결과여도)."""
    path = _write_result(world, verdict="fail", failed_step="관문", checks=_FAILED_CHECKS,
                         bundle_sums=BUNDLE_SUMS)  # fmt: skip
    assert _import(path) == 3
    assert "bundle_sums" in capsys.readouterr().out
    _nothing_recorded(world)


def test_import_failed_result_with_null_sums_is_recorded(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-29, 설계 §5: 실패 결과는 bundle 과 bundle_sums 가 함께 null 이면 기록한다."""
    path = _write_result(world, verdict="fail", failed_step="관문", checks=_FAILED_CHECKS)
    assert json.loads(path.read_text(encoding="utf-8"))["bundle_sums"] is None
    assert _import(path) == 1
    assert _rows(world, "SELECT count(*) FROM build_result") == [(1,)]
    assert _rows(world, "SELECT status FROM release") == [("build_failed",)]


# ---------------------------------------------------------------- build.ps1


def test_build_ps1_writes_bundle_sums_field() -> None:
    """T-29, 설계 §0-3·§5: build-result.json 에 bundle_sums. schema 는 v2 그대로."""
    text = BUILD_PS1.read_text(encoding="utf-8-sig")
    assert "bundle_sums" in text and "sf.build-result.v2" in text


@needs_pwsh
def test_bundle_step_result_sums_rebuild_bundle_sha(tmp_path: Path) -> None:
    """T-29, BR-19: 8단계 뒤 bundle_sums 로 다시 만든 파일(BOM + 글)의 해시가 bundle_sha256."""
    bundle, result, _ = _run_bundle(tmp_path)
    sums = result["bundle_sums"]
    assert isinstance(sums, str) and not sums.startswith("\ufeff")
    assert _sha(sums) == result["bundle_sha256"].lower()
    assert BOM + sums.encode() == (bundle / "SHA256SUMS.txt").read_bytes()


@needs_pwsh
def test_bundle_step_failure_has_null_sums(tmp_path: Path) -> None:
    """T-29, 설계 §5: 8단계가 실패하면 bundle_sums 도 null."""
    _, result, _ = _run_bundle(tmp_path, internal=False)
    assert "bundle_sums" in result and result["bundle_sums"] is None
