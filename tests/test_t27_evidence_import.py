"""T-27 `sf evidence --import <build-result.json>` 테스트 (가져오기만. 증거 묶음은 T-29).

관련: T-27, F-15, AC-15.4~15.5, BR-19, BR-20, 7-cli-spec §5(build-result.json)·§3 `sf evidence`.
설계: sf-pilot/t27-design.md §4.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 공장 DB 에는 T-26 이 만든 것과 같은
release·build_kit 행을 직접 심는다.

구현이 맞춰야 할 인터페이스
=======================

명령 `sf evidence --import <경로> [--json]`, 이름 "evidence" (프로젝트 안에서 실행. `--previous` 와
증거 묶음 만들기는 T-29 이고 test_t29_*.py 가 본다).
    `sf/cli/evidence.py`: run_evidence_import(report, project, conn, options) / render 함수.
    시계는 `sf.cli._now` (테스트가 monkeypatch 로 고정).

build-result.json (schema "sf.build-result.v2"):
    project, kit_sha256(문자열 또는 null), commit, built_at, python, pyinstaller, package_sha256,
    checks[{no, name, verdict("pass"|"fail"|"skipped"), note}], network{verdict, blocked}, memo,
    verdict("pass"|"fail"), failed_step(문자열|null)

종료 코드 (정한 것)
    3  사용 오류: 파일 없음·JSON 아님·schema 다름·필수 필드 없음/형식 틀림 (기존 CLI 의 usage_error)
    1  kit_sha256 이 null(저장소 방식 결과)이거나 공장 DB 의 build_kit.sha256 에 없음 (BR-19),
       project 가 이 프로젝트가 아님, commit 이 그 묶음 release 의 commit_sha 와 다름,
       그 묶음의 통과한 결과를 이미 가져옴(실패한 결과 뒤에는 다시 빌드한 결과를 받는다),
       가져온 결과의 verdict 가 fail(기록은 남기고 종료 1)
    0  verdict pass 로 가져옴
    거부(1·3)는 DB 행도, 복사본도 만들지 않는다.

기록 (한 트랜잭션)
    build_result(build_kit_id, built_at=파일 값, device=memo, package_sha256, gate_verdict=verdict,
                 smoke_verdict=검사 17 의 판정(없으면 NULL), imported_at=지금)
    gate_result(gate='build', verdict, commit_sha=commit, run_id=이번 실행)
    check_result: 검사 번호별 (pass/fail 만. skipped 는 기록하지 않는다), output_path 는
                 .sf/runs/<RUN-ID>/build/build-result.json (가져온 파일의 바이트 복사본)
    release.status: pass -> 'ready'(BR-19 반입 가능), fail -> 'build_failed' (마지막 결과를 따른다)
출력: 마지막 줄 다음 할 일에 pass 면 `sf evidence (증거 묶음)`, fail 이면 새 묶음.
--json data: verdict, release_status, build_result_id, kit_sha256, package_sha256, result_copy.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.store import SqliteApprovalRepository, open_store
from sf.approval.ports import NewApproval
from tests.test_t26_build_kit import NOW, PKG, SF_TOML, _commit, _git, _write

KIT_SHA = hashlib.sha256(b"fake SHA256SUMS of the kit").hexdigest()
# T-29: 묶음 해시는 BOM + bundle_sums 의 sha256 이어야 가져온다.
BUNDLE_SUMS = f"{'1' * 64}  edu-record/edu-record.exe\n"
BUNDLE_SHA = hashlib.sha256(b"\xef\xbb\xbf" + BUNDLE_SUMS.encode()).hexdigest()
PACKAGE_SHA = hashlib.sha256(b"fake package-SHA256SUMS").hexdigest()
BUILT_AT = "2027-02-12T10:30:00+09:00"
MEMO = "빌드 PC 1호기, 인터넷 차단"
CHECKS = [
    {"no": 1, "name": "테스트", "verdict": "pass", "note": "12 passed"},
    {"no": 2, "name": "커버리지 80", "verdict": "pass", "note": "91%"},
    {"no": 8, "name": "pip-audit", "verdict": "skipped", "note": "인터넷 필요"},
    {"no": 17, "name": "패키지 실행 시험", "verdict": "pass", "note": "SC-01"},
]


def _result(**changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema": "sf.build-result.v2",
        "bundle": "edu-record-0.1.0-win64",
        "bundle_sha256": BUNDLE_SHA,
        "bundle_sums": BUNDLE_SUMS,
        "project": PKG,
        "kit_sha256": KIT_SHA,
        "commit": "",
        "built_at": BUILT_AT,
        "python": "3.14.2",
        "pyinstaller": "6.0.0",
        "package_sha256": PACKAGE_SHA,
        "checks": CHECKS,
        "network": {"verdict": "pass", "blocked": 0},
        "memo": MEMO,
        "verdict": "pass",
        "failed_step": None,
    }
    body.update(changes)
    if body["verdict"] == "fail":
        # T-28: 8단계 전에 멈춘 실패 결과에는 묶음이 없다. 시험이 따로 정한 필드는 둔다.
        empty = ("bundle", "bundle_sha256", "bundle_sums")
        body.update({k: None for k in empty if k not in changes})
    return body


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db = tmp_path / "state" / "factory.db"
    monkeypatch.setenv("SF_DB", str(db))
    monkeypatch.setenv("SF_APPROVER", "이품질")
    root = tmp_path / "work" / PKG
    root.mkdir(parents=True)
    _write(root, "sf.toml", SF_TOML)
    _git(root, "init", "-q", "-b", "main")
    world: dict[str, Any] = {"root": root, "db": db, "tmp": tmp_path}
    commit = _commit(world, "initial")
    conn = open_store(db)
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES ('p1', ?, ?, '/w')",
        (NOW.isoformat(), PKG),
    )
    approval_id = SqliteApprovalRepository(conn).add_approval(
        NewApproval(NOW.isoformat(), "final", "commit", commit, commit, "이품질", "approved", None)
    )
    conn.execute(
        "INSERT INTO release (id, created_at, package_id, version, commit_sha, final_approval_id, "
        "status) VALUES ('rel1', ?, 'p1', '0.1.0', ?, ?, 'kit_created')",
        (NOW.isoformat(), commit, approval_id),
    )
    conn.execute(
        "INSERT INTO build_kit (id, created_at, release_id, path, sha256, python_version, "
        "wheel_count) VALUES ('kit1', ?, 'rel1', '/kits/k1', ?, '3.14.2', 4)",
        (NOW.isoformat(), KIT_SHA),
    )
    conn.commit()
    conn.close()
    monkeypatch.chdir(root)
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    world["commit"] = commit
    return world


def _write_result(world: dict[str, Any], name: str = "build-result.json", **changes: Any) -> Path:
    path: Path = world["tmp"] / "usb" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    body = _result(**changes)
    if body["commit"] == "":
        body["commit"] = world["commit"]
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _import(path: Path | str, *args: str) -> int:
    return cli.main(["evidence", "--import", str(path), *args])


def _rows(world: dict[str, Any], sql: str) -> list[tuple[Any, ...]]:
    conn = open_store(world["db"])
    try:
        return [tuple(r) for r in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def _nothing_recorded(world: dict[str, Any]) -> None:
    for table in ("build_result", "gate_result", "check_result"):
        assert _rows(world, f"SELECT count(*) FROM {table}") == [(0,)], table
    assert _rows(world, "SELECT status FROM release") == [("kit_created",)]
    assert not list((world["root"] / ".sf" / "runs").glob("RUN-*/build/*"))


# ---------------------------------------------------------------- 거부: 형식 오류 (종료 3)


def test_import_missing_file_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, 7-cli-spec §1.1: 파일이 없으면 종료 3, 다음 할 일 줄이 있다."""
    assert _import(world["tmp"] / "nothing.json") == 3
    out = capsys.readouterr().out
    assert "nothing.json" in out and out.splitlines()[-1].startswith("다음: ")
    _nothing_recorded(world)


def test_import_not_json_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27: JSON 이 아니면 종료 3."""
    path = world["tmp"] / "usb" / "build-result.json"
    path.parent.mkdir()
    path.write_text("{깨진 json", encoding="utf-8")
    assert _import(path) == 3
    assert "build-result.json" in capsys.readouterr().out
    _nothing_recorded(world)


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        ({"schema": "sf.build-result.v0"}, "schema"),
        ({"schema": None}, "schema"),
        ({"verdict": "maybe"}, "verdict"),
        ({"built_at": "어제"}, "built_at"),
        ({"checks": "없음"}, "checks"),
        ({"checks": [{"no": 99, "name": "x", "verdict": "pass", "note": ""}]}, "checks"),
        ({"checks": [{"no": 1, "name": "x", "verdict": "good", "note": ""}]}, "checks"),
        ({"package_sha256": "abc"}, "package_sha256"),
    ],
)
def test_import_malformed_fields_are_usage_errors(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], change: dict[str, Any], needle: str
) -> None:
    """T-27: schema 가 다르거나 필드 형식이 틀리면 종료 3, 어느 필드인지 알린다."""
    assert _import(_write_result(world, **change)) == 3
    assert needle in capsys.readouterr().out
    _nothing_recorded(world)


@pytest.mark.parametrize("field", ["kit_sha256", "built_at", "verdict", "checks", "commit"])
def test_import_missing_required_field_is_usage_error(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], field: str
) -> None:
    """T-27: 필수 필드가 아예 없으면 종료 3."""
    path = _write_result(world)
    body = json.loads(path.read_text(encoding="utf-8"))
    del body[field]
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    assert _import(path) == 3
    assert field in capsys.readouterr().out
    _nothing_recorded(world)


# ---------------------------------------------------------------- 거부: 해시 (종료 1)


def test_import_repo_mode_result_without_kit_sha256_is_rejected(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, BR-19: 저장소 방식 결과(kit_sha256 null)는 증거가 될 수 없어 종료 1."""
    assert _import(_write_result(world, kit_sha256=None)) == 1
    out = capsys.readouterr().out
    assert "kit_sha256" in out and "묶음" in out
    _nothing_recorded(world)


def test_import_unknown_kit_hash_is_rejected(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, BR-19: 공장 DB 의 build_kit.sha256 에 없는 묶음 해시는 종료 1, 아무것도 쓰지 않는다."""
    other = hashlib.sha256(b"other kit").hexdigest()
    assert _import(_write_result(world, kit_sha256=other)) == 1
    out = capsys.readouterr().out
    assert other[:12] in out and "build_kit" in out
    assert out.splitlines()[-1].startswith("다음: ")
    _nothing_recorded(world)


def test_import_one_character_off_hash_is_rejected(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, BR-19: 한 글자만 달라도 거부."""
    off = KIT_SHA[:-1] + ("0" if KIT_SHA[-1] != "0" else "1")
    assert _import(_write_result(world, kit_sha256=off)) == 1
    _nothing_recorded(world)


# ---------------------------------------------------------------- 정상: 통과 결과


def test_import_pass_records_build_result(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, AC-15.5, BR-19: 통과 결과를 build_result 에 기록한다."""
    assert _import(_write_result(world)) == 0
    assert _rows(
        world,
        "SELECT build_kit_id, built_at, device, package_sha256, gate_verdict, smoke_verdict, "
        "imported_at FROM build_result",
    ) == [("kit1", BUILT_AT, MEMO, PACKAGE_SHA, "pass", "pass", NOW.isoformat())]


def test_import_pass_records_build_gate_and_checks(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, BR-20: gate_result(build) 한 건과 검사 번호별 check_result (skipped 는 빼고)."""
    assert _import(_write_result(world, "build-result.json")) == 0
    assert _rows(world, "SELECT gate, verdict, commit_sha FROM gate_result") == [
        ("build", "pass", world["commit"])
    ]
    assert _rows(
        world, "SELECT check_no, check_name, verdict FROM check_result ORDER BY check_no"
    ) == [(1, "테스트", "pass"), (2, "커버리지 80", "pass"), (17, "패키지 실행 시험", "pass")]
    run = _rows(world, "SELECT run_id FROM gate_result")[0][0]
    assert _rows(world, f"SELECT count(*) FROM run WHERE id = '{run}'") == [(1,)]


def test_import_copies_result_under_run_build_folder(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, 설계 §4: 가져온 파일을 .sf/runs/<RUN-ID>/build/build-result.json 에 그대로 복사하고
    check_result.output_path 가 그 경로다."""
    path = _write_result(world, "from-usb.json")
    assert _import(path, "--json") == 0
    envelope = json.loads(capsys.readouterr().out)
    run_id = envelope["run_id"]
    copy = world["root"] / ".sf" / "runs" / run_id / "build" / "build-result.json"
    assert copy.read_bytes() == path.read_bytes()
    paths = {r[0] for r in _rows(world, "SELECT output_path FROM check_result")}
    assert len(paths) == 1
    assert Path(paths.pop()).resolve() == copy.resolve()
    assert Path(envelope["data"]["result_copy"]).resolve() == copy.resolve()


def test_import_pass_moves_release_to_ready(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, BR-19: 통과한 결과가 돌아와 해시가 맞고 final 승인이 있으면 release 는 'ready'."""
    assert _import(_write_result(world)) == 0
    assert _rows(world, "SELECT status FROM release") == [("ready",)]


def test_import_pass_output_points_to_evidence_pack(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, T-29: 통과하면 다음 할 일은 증거 묶음 만들기."""
    assert _import(_write_result(world)) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("sf evidence · ")
    assert out.splitlines()[-1] == "다음: sf evidence (증거 묶음)"


def test_import_json_envelope(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    """T-27, 7-cli-spec §6: --json 은 sf.v1 봉투 한 개, data 에 가져온 결과 요약."""
    assert _import(_write_result(world), "--json") == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["schema"] == "sf.v1" and envelope["command"] == "evidence"
    assert envelope["exit_code"] == 0 and envelope["next"] == "sf evidence (증거 묶음)"
    data = envelope["data"]
    assert data["verdict"] == "pass" and data["release_status"] == "ready"
    assert data["kit_sha256"] == KIT_SHA and data["package_sha256"] == PACKAGE_SHA
    assert data["build_result_id"] == _rows(world, "SELECT id FROM build_result")[0][0]


# ---------------------------------------------------------------- 정상: 실패 결과


def test_import_failed_build_is_recorded_and_release_build_failed(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27: 실패한 빌드 결과도 기록한다. release 는 'build_failed', 종료 1, 실패 단계를 알린다."""
    failed = [
        {"no": 1, "name": "테스트", "verdict": "fail", "note": "2 failed"},
        {"no": 2, "name": "커버리지 80", "verdict": "pass", "note": "91%"},
    ]
    path = _write_result(world, verdict="fail", failed_step="관문", checks=failed)
    assert _import(path) == 1
    out = capsys.readouterr().out
    assert "관문" in out and out.splitlines()[-1].startswith("다음: ")
    assert "증거 묶음" not in out.splitlines()[-1]
    assert _rows(world, "SELECT status FROM release") == [("build_failed",)]
    assert _rows(world, "SELECT gate_verdict, smoke_verdict FROM build_result") == [("fail", None)]
    assert _rows(world, "SELECT gate, verdict FROM gate_result") == [("build", "fail")]
    assert _rows(world, "SELECT check_no, verdict FROM check_result ORDER BY check_no") == [
        (1, "fail"),
        (2, "pass"),
    ]


# ---------------------------------------------------------------- 두 번째 가져오기


def test_import_same_result_twice_is_rejected(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, BR-20: 같은 묶음 통과 결과를 두 번 가져오면 두 번째는 종료 1(이미 있음), 기록 불변."""
    path = _write_result(world)
    assert _import(path) == 0
    capsys.readouterr()
    before = {
        t: _rows(world, f"SELECT count(*) FROM {t}")
        for t in ("build_result", "gate_result", "check_result", "run")
    }
    runs_before = sorted(p.name for p in (world["root"] / ".sf" / "runs").glob("RUN-*/build/*"))
    assert _import(path) == 1
    out = capsys.readouterr().out
    assert "이미" in out and out.splitlines()[-1].startswith("다음: ")
    for table in ("build_result", "gate_result", "check_result"):
        assert _rows(world, f"SELECT count(*) FROM {table}") == before[table], table
    assert _rows(world, "SELECT status FROM release") == [("ready",)]
    runs_after = sorted(p.name for p in (world["root"] / ".sf" / "runs").glob("RUN-*/build/*"))
    assert runs_after == runs_before


_FAILED_CHECKS = [{"no": 1, "name": "테스트", "verdict": "fail", "note": "2 failed"}]


def test_import_pass_after_failed_result_is_accepted(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27 (사용자 결정 2): 실패 결과 뒤 같은 묶음으로 다시 빌드한 통과 결과는 받고 ready."""
    failed = _write_result(world, "first.json", verdict="fail", failed_step="관문",
                           checks=_FAILED_CHECKS)  # fmt: skip
    assert _import(failed) == 1
    assert _rows(world, "SELECT status FROM release") == [("build_failed",)]
    assert _import(_write_result(world, "second.json")) == 0
    assert _rows(world, "SELECT status FROM release") == [("ready",)]
    assert _rows(world, "SELECT gate_verdict FROM build_result ORDER BY rowid") == [
        ("fail",),
        ("pass",),
    ]
    assert _rows(world, "SELECT count(*) FROM gate_result WHERE gate = 'build'") == [(2,)]


def test_import_failed_result_after_failed_result_is_accepted(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27 (사용자 결정 2): 실패 뒤 또 실패한 결과도 받는다. 상태는 build_failed 그대로."""
    for name in ("first.json", "second.json"):
        path = _write_result(world, name, verdict="fail", failed_step="관문",
                             checks=_FAILED_CHECKS)  # fmt: skip
        assert _import(path) == 1
    assert _rows(world, "SELECT count(*) FROM build_result") == [(2,)]
    assert _rows(world, "SELECT status FROM release") == [("build_failed",)]


def test_import_failed_result_after_pass_is_rejected(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27 (사용자 결정 2): 통과 결과가 이미 있으면 뒤의 실패 결과도 거부하고 ready 를 지킨다."""
    assert _import(_write_result(world, "first.json")) == 0
    capsys.readouterr()
    failed = _write_result(world, "second.json", verdict="fail", failed_step="관문",
                           checks=_FAILED_CHECKS)  # fmt: skip
    assert _import(failed) == 1
    assert "이미" in capsys.readouterr().out
    assert _rows(world, "SELECT count(*) FROM build_result") == [(1,)]
    assert _rows(world, "SELECT status FROM release") == [("ready",)]


def test_import_result_of_other_project_is_rejected(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27 (사용자 결정 3): build-result 의 project 가 이 프로젝트가 아니면 종료 1, 쓰지 않는다."""
    assert _import(_write_result(world, project="other-project")) == 1
    out = capsys.readouterr().out
    assert "other-project" in out and out.splitlines()[-1].startswith("다음: ")
    _nothing_recorded(world)


def test_import_result_with_other_commit_is_rejected(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27 (사용자 결정 3): commit 이 묶음 release 의 commit_sha 와 다르면 종료 1, 쓰지 않는다."""
    other = "0" * 40
    assert _import(_write_result(world, commit=other)) == 1
    out = capsys.readouterr().out
    assert other in out and "커밋" in out
    _nothing_recorded(world)


def test_evidence_without_import_needs_ready_release(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, T-29, BR-19: --import 없이 실행해도 ready 릴리스가 없으면 3, 아무것도 남기지 않는다."""
    assert cli.main(["evidence"]) == 3
    assert capsys.readouterr().out.splitlines()[-1].startswith("다음: ")
    assert _rows(world, "SELECT count(*) FROM evidence_pack") == [(0,)]
    assert not (world["root"] / "evidence").exists()
    _nothing_recorded(world)
