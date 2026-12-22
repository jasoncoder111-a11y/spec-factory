"""T-28 `sf evidence --import` 반입 묶음 테스트: build-result v2, release_bundle 기록.

관련: T-28, F-17, AC-17.4, BR-19, BR-20, 7-cli-spec §5. 설계: sf-pilot/t28-design.md §5.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 픽스처는 T-27 가져오기 테스트의 것을
쓴다 (그 테스트의 결과 파일은 v2 로 고쳤다).

구현이 맞춰야 할 것
===================

schema 는 "sf.build-result.v2" 만 받는다 (v1 이나 다른 값은 종료 3). 새 필드
    bundle         문자열 또는 null (`<project>-<version>-win64`)
    bundle_sha256  64자 16진수 또는 null (묶음 SHA256SUMS.txt 의 해시)
    둘 다 있거나 둘 다 null. 어긋나거나 형식이 틀리면 종료 3.
    verdict 가 pass 이고 kit 방식(kit_sha256 있음)인데 둘이 null 이면 종료 3.
통과 결과를 기록할 때 같은 트랜잭션에서 release_bundle(release_id, build_result_id,
    path=bundle, sha256=bundle_sha256) 한 행을 쓴다. 실패 결과에는 쓰지 않는다.
거부(3)는 DB 행도 복사본도 만들지 않는다.
출력: `--json` data.bundle_sha256, 사람 출력에 `반입 묶음` 줄(`<bundle> <해시 앞 12자>…`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests import test_t27_evidence_import as t27
from tests.test_t27_evidence_import import (
    _FAILED_CHECKS,
    BUNDLE_SHA,
    _import,
    _nothing_recorded,
    _rows,
    _write_result,
)

# T-27 의 world 픽스처를 그대로 쓴다 (가져오기만 하면 린터가 쓰지 않은 이름으로 본다).
world = t27.world

BUNDLE = "edu-record-0.1.0-win64"


# ---------------------------------------------------------------- schema


@pytest.mark.parametrize("schema", ["sf.build-result.v1", "sf.build-result.v3", "sf.v1"])
def test_import_accepts_only_build_result_v2(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], schema: str
) -> None:
    """T-28, 설계 §5: v2 만 받는다. v1 등은 종료 3, schema 를 알리고 아무것도 쓰지 않는다."""
    assert _import(_write_result(world, schema=schema)) == 3
    out = capsys.readouterr().out
    assert "schema" in out and "sf.build-result.v2" in out
    assert out.splitlines()[-1].startswith("다음: ")
    _nothing_recorded(world)


def test_import_v2_pass_is_accepted(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: v2 통과 결과는 0 으로 가져온다."""
    assert _import(_write_result(world)) == 0
    assert _rows(world, "SELECT status FROM release") == [("ready",)]


# ---------------------------------------------------------------- 필드 형식 (종료 3)


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        ({"bundle": 5}, "bundle"),
        ({"bundle": ["a"]}, "bundle"),
        ({"bundle_sha256": "abc"}, "bundle_sha256"),
        ({"bundle_sha256": "g" * 64}, "bundle_sha256"),
        ({"bundle_sha256": 7}, "bundle_sha256"),
        ({"bundle_sha256": "a" * 63}, "bundle_sha256"),
        ({"bundle_sha256": "a" * 65}, "bundle_sha256"),
    ],
)
def test_import_malformed_bundle_fields_are_usage_errors(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], change: dict[str, Any], needle: str
) -> None:
    """T-28: bundle 은 문자열|null, bundle_sha256 은 64자 16진수|null. 틀리면 종료 3."""
    assert _import(_write_result(world, **change)) == 3
    assert needle in capsys.readouterr().out
    _nothing_recorded(world)


@pytest.mark.parametrize(
    "change",
    [{"bundle": None}, {"bundle_sha256": None}],
    ids=["bundle-null-only", "sha-null-only"],
)
def test_import_bundle_fields_must_both_be_present_or_both_null(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], change: dict[str, Any]
) -> None:
    """T-28: 하나만 null 이면 종료 3."""
    assert _import(_write_result(world, **change)) == 3
    out = capsys.readouterr().out
    assert "bundle" in out
    _nothing_recorded(world)


@pytest.mark.parametrize("field", ["bundle", "bundle_sha256"])
def test_import_missing_bundle_field_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], field: str
) -> None:
    """T-28: 필드가 아예 없어도 종료 3 (v2 는 두 필드를 항상 적는다)."""
    path = _write_result(world)
    body = json.loads(path.read_text(encoding="utf-8"))
    del body[field]
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    assert _import(path) == 3
    assert field in capsys.readouterr().out
    _nothing_recorded(world)


def test_import_pass_with_kit_but_no_bundle_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, 설계 §5: 통과인데 kit 방식 결과에 묶음이 없으면 종료 3 (둘 다 null)."""
    path = _write_result(world, bundle=None, bundle_sha256=None, bundle_sums=None)
    assert _import(path) == 3
    out = capsys.readouterr().out
    assert "bundle" in out and "묶음" in out
    _nothing_recorded(world)


def test_import_uppercase_hex_bundle_sha_is_accepted(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 16진수는 대소문자를 가리지 않고 받는다 (PowerShell Get-FileHash 는 대문자)."""
    assert _import(_write_result(world, bundle_sha256=BUNDLE_SHA.upper())) == 0
    sha = _rows(world, "SELECT sha256 FROM release_bundle")[0][0]
    assert sha.lower() == BUNDLE_SHA


# ---------------------------------------------------------------- release_bundle 기록


def test_import_pass_records_release_bundle(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, AC-17.4: 통과하면 release_bundle 한 행(path=bundle, sha256, 결과 연결)."""
    assert _import(_write_result(world, bundle=BUNDLE)) == 0
    result_id = _rows(world, "SELECT id FROM build_result")[0][0]
    assert _rows(world, "SELECT release_id, build_result_id, path, sha256 FROM release_bundle") == [
        ("rel1", result_id, BUNDLE, BUNDLE_SHA)
    ]


def test_import_pass_after_failed_result_records_bundle_of_pass(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 실패 결과 뒤 다시 빌드한 통과 결과에 release_bundle 이 연결된다."""
    failed = _write_result(world, "first.json", verdict="fail", failed_step="관문",
                           checks=_FAILED_CHECKS)  # fmt: skip
    assert _import(failed) == 1
    assert _rows(world, "SELECT count(*) FROM release_bundle") == [(0,)]
    assert _import(_write_result(world, "second.json")) == 0
    passed = _rows(world, "SELECT id FROM build_result WHERE gate_verdict = 'pass'")[0][0]
    assert _rows(world, "SELECT build_result_id FROM release_bundle") == [(passed,)]


def test_import_failed_result_has_no_release_bundle(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 실패 결과(묶음 null)는 기록은 하되 release_bundle 은 만들지 않는다."""
    path = _write_result(world, verdict="fail", failed_step="관문", checks=_FAILED_CHECKS)
    assert _import(path) == 1
    assert _rows(world, "SELECT count(*) FROM build_result") == [(1,)]
    assert _rows(world, "SELECT count(*) FROM release_bundle") == [(0,)]


def test_import_failed_result_at_bundle_step_has_null_bundle_and_is_recorded(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 8단계(반입 묶음)에서 실패한 결과도 bundle 이 null 이면 받아 기록한다. 종료 1."""
    path = _write_result(
        world, verdict="fail", failed_step="반입 묶음", checks=_FAILED_CHECKS, bundle=None
    )
    assert _import(path) == 1
    out = capsys.readouterr().out
    assert "반입 묶음" in out
    assert _rows(world, "SELECT status FROM release") == [("build_failed",)]
    assert _rows(world, "SELECT count(*) FROM release_bundle") == [(0,)]


def test_import_rejected_second_pass_does_not_touch_release_bundle(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 이미 통과한 묶음을 다시 가져오면(종료 1) release_bundle 은 그대로 한 행."""
    path = _write_result(world)
    assert _import(path) == 0
    before = _rows(world, "SELECT id, path, sha256 FROM release_bundle")
    assert _import(path) == 1
    assert _rows(world, "SELECT id, path, sha256 FROM release_bundle") == before


def test_import_rejection_writes_no_release_bundle(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 해시가 안 맞아 거부(종료 1)하면 release_bundle 도 없다."""
    assert _import(_write_result(world, kit_sha256="0" * 64)) == 1
    assert _rows(world, "SELECT count(*) FROM release_bundle") == [(0,)]
    _nothing_recorded(world)


# ---------------------------------------------------------------- 출력


def test_import_json_has_bundle_sha256(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, 7-cli-schema: --json data 에 bundle_sha256 (소문자 16진수 원본)."""
    assert _import(_write_result(world), "--json") == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["bundle_sha256"] == BUNDLE_SHA


def test_import_text_output_has_bundle_line(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, 설계 §5: `[통과] 반입 묶음 <bundle> <앞 12자>…` 한 줄."""
    assert _import(_write_result(world, bundle=BUNDLE)) == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if "반입 묶음" in ln]
    assert len(lines) == 1
    assert BUNDLE in lines[0] and BUNDLE_SHA[:12] in lines[0] and lines[0].startswith("[통과]")


def test_import_failed_text_output_has_no_bundle_line(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 묶음이 없는 실패 결과의 출력에는 `반입 묶음` 성공 줄이 없다."""
    path = _write_result(world, verdict="fail", failed_step="관문", checks=_FAILED_CHECKS)
    assert _import(path) == 1
    assert "[통과] 반입 묶음" not in capsys.readouterr().out


def test_import_json_of_failed_result_has_null_bundle_sha256(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 실패 결과의 --json data.bundle_sha256 은 null."""
    path: Path = _write_result(world, verdict="fail", failed_step="관문", checks=_FAILED_CHECKS)
    assert _import(path, "--json") == 1
    assert json.loads(capsys.readouterr().out)["data"]["bundle_sha256"] is None
