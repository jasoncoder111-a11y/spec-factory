"""T-28 `sf build-kit` 묶음의 release/ 폴더 테스트: 고지·라이선스 전문·설명서·증거 요약.

관련: T-28, F-17, AC-17.1~17.4, BR-28, 7-cli-spec §5. 설계: sf-pilot/t28-design.md §2.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 픽스처는 T-26 테스트의 것을 쓴다.

구현이 맞춰야 할 것
===================

묶음 <out>/release/ (묶음 SHA256SUMS 에 들어간다. 텍스트는 UTF-8 이고 BOM 이 있어도 된다)
    THIRD_PARTY_NOTICES.txt  머리(`<project> <version> 오픈소스 고지`, 커밋 전체, 항목 수) ->
                             notices.json 순서의 `이름 버전 라이선스` 줄 -> 항목마다 구분선,
                             `이름 버전 (라이선스)`, 전문
    licenses/<name>-<version>.txt  항목마다 하나, 내용은 전문. 파일 이름에 못 쓰는 글자는 `_`
    README.txt               packaging/docs/README.txt 의 @PROJECT@ @VERSION@ @COMMIT@(전체)
                             @PYTHON@ 를 채운 것. 모르는 @X@ 는 그대로
    evidence-summary.json    schema "sf.kit-summary.v1": project, version, commit, python,
                             created_at, approvals[{stage, approver, decided_at, commit}] (backend·
                             final 의 유효한 승인), gates[{gate, run, commit, finished_at,
                             checks[{no, name, verdict}]}] (대상 커밋의 backend·e2e 마지막 통과),
                             licenses{summary{allowed,conditional,approved,unknown,forbidden},
                             exceptions[{name, license, approved_by, approved_on}]}

요구 파일: packaging/docs/README.txt 가 더해진다 (없으면 종료 3).
notices.json 검사 (종료 3, 묶음·DB 기록 없음): 모든 항목에 비어 있지 않은 문자열 text 가 있다.
    쓰임 runtime 인 wheel 마다 정규화한 이름·같은 버전의 항목이 있다. 빠지면 `이름 버전` 목록과
    "packaging/notices.json 에 빠진 항목" 안내. build·gate 쓰임 wheel 은 없어도 된다.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from sf.adapters.store import SqliteApprovalRepository, open_store
from sf.approval.ports import NewApproval
from tests import test_t26_build_kit as t26
from tests.test_t26_build_kit import (
    ALLOWLIST,
    NOTICES,
    NOW,
    PKG,
    README_TEMPLATE,
    _approve_final,
    _build,
    _commit,
    _count,
    _edit,
    _exception,
    _refused,
    _run_json,
    _write,
)

# T-26 의 world 픽스처를 그대로 쓴다 (가져오기만 하면 린터가 쓰지 않은 이름으로 본다).
world = t26.world

LATER = "2027-02-10T13:00:00+00:00"
EARLIER = "2027-02-09T09:00:00+00:00"


def _kit(world: dict[str, Any]) -> Path:
    out: Path = world["out"]
    return out


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def _release(world: dict[str, Any]) -> Path:
    return _kit(world) / "release"


def _with_texts(world: dict[str, Any], notices: list[dict[str, str]]) -> None:
    _edit(world, "packaging/notices.json", json.dumps(notices, ensure_ascii=False))


TEXTS = [
    {"name": "Django", "version": "5.2.1", "license": "BSD-3-Clause", "text": "장고 전문 BSD 본문"},
    {"name": "htmx", "version": "2.0.11", "license": "0BSD", "text": "htmx 전문 0BSD 본문"},
    {"name": "Pretendard", "version": "1.3.9", "license": "OFL-1.1", "text": "글꼴 전문 OFL 본문"},
]


# ---------------------------------------------------------------- THIRD_PARTY_NOTICES.txt


def test_release_notices_file_has_header_list_and_full_texts(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, AC-17.1, BR-28: 머리(이름 버전·커밋·항목 수), 목록 줄, 항목별 전문 순서."""
    _with_texts(world, TEXTS)
    _approve_final(world)
    assert _build(world) == 0
    text = _text(_release(world) / "THIRD_PARTY_NOTICES.txt")
    lines = text.splitlines()
    assert lines[0].strip() == f"{PKG} 0.1.0 오픈소스 고지"
    head = "\n".join(lines[:6])
    assert world["commit"] in head and "3" in head
    listing = ["Django 5.2.1 BSD-3-Clause", "htmx 2.0.11 0BSD", "Pretendard 1.3.9 OFL-1.1"]
    positions = [text.index(line) for line in listing]
    assert positions == sorted(positions)
    headings = ["Django 5.2.1 (BSD-3-Clause)", "htmx 2.0.11 (0BSD)", "Pretendard 1.3.9 (OFL-1.1)"]
    bodies = ["장고 전문 BSD 본문", "htmx 전문 0BSD 본문", "글꼴 전문 OFL 본문"]
    last = positions[-1]
    for heading, body in zip(headings, bodies, strict=True):
        at = text.index(heading, last)
        assert text.index(body, at) > at
        last = text.index(body, at)
    # 목록은 전문보다 앞에 있다.
    assert positions[-1] < text.index(headings[0])


def test_release_notices_follow_notices_json_order(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 목록 순서는 notices.json 순서(이름순이 아니다)."""
    _with_texts(world, [TEXTS[2], TEXTS[0], TEXTS[1]])
    _approve_final(world)
    assert _build(world) == 0
    text = _text(_release(world) / "THIRD_PARTY_NOTICES.txt")
    order = [text.index(f"{n['name']} {n['version']} {n['license']}") for n in
             (TEXTS[2], TEXTS[0], TEXTS[1])]  # fmt: skip
    assert order == sorted(order)


# ---------------------------------------------------------------- licenses/


def test_release_licenses_folder_has_one_file_per_notice(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, AC-17.1: licenses/<name>-<version>.txt 가 항목마다 하나, 내용은 전문."""
    _with_texts(world, TEXTS)
    _approve_final(world)
    assert _build(world) == 0
    folder = _release(world) / "licenses"
    assert sorted(p.name for p in folder.iterdir()) == [
        "Django-5.2.1.txt",
        "Pretendard-1.3.9.txt",
        "htmx-2.0.11.txt",
    ]
    assert _text(folder / "Django-5.2.1.txt").strip() == "장고 전문 BSD 본문"
    assert _text(folder / "htmx-2.0.11.txt").strip() == "htmx 전문 0BSD 본문"


def test_release_license_file_names_replace_unsafe_characters(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 파일 이름에 못 쓰는 글자(/ : 등)는 `_` 로 바꾼다."""
    odd = [
        *TEXTS,
        {"name": "a/b", "version": "1.0", "license": "MIT", "text": "슬래시 전문"},
        {"name": "c:d", "version": "2.0", "license": "MIT", "text": "콜론 전문"},
    ]
    _with_texts(world, odd)
    _approve_final(world)
    assert _build(world) == 0
    folder = _release(world) / "licenses"
    assert _text(folder / "a_b-1.0.txt").strip() == "슬래시 전문"
    assert _text(folder / "c_d-2.0.txt").strip() == "콜론 전문"
    assert all(p.parent == folder for p in folder.rglob("*") if p.is_file())


# ---------------------------------------------------------------- README.txt


def test_release_readme_fills_known_placeholders_and_keeps_unknown(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, AC-17.2: @PROJECT@ @VERSION@ @COMMIT@(전체) @PYTHON@ 를 채우고, 모르는 @X@ 는 둔다."""
    _approve_final(world)
    assert _build(world) == 0
    text = _text(_release(world) / "README.txt")
    expected = (
        README_TEMPLATE.replace("@PROJECT@", PKG)
        .replace("@VERSION@", "0.1.0")
        .replace("@COMMIT@", world["commit"])
        .replace("@PYTHON@", "3.14.2")
    )
    assert text == expected
    assert "@UNKNOWN@" in text
    for name in ("@PROJECT@", "@VERSION@", "@COMMIT@", "@PYTHON@"):
        assert name not in text


def test_release_readme_uses_version_option(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: --version 으로 정한 버전이 설명서에 들어간다."""
    _approve_final(world)
    assert _build(world, "--version", "1.2.3") == 0
    assert "1.2.3" in _text(_release(world) / "README.txt")


def test_build_kit_requires_docs_readme(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, 설계 §2: packaging/docs/README.txt 가 없으면 종료 3, 이름을 나열, 아무것도 안 만듦."""
    (world["root"] / "packaging" / "docs" / "README.txt").unlink()
    _commit(world, "remove readme")
    _approve_final(world)
    out = _refused(world, capsys)
    assert "packaging/docs/README.txt" in out
    assert world["downloader"].calls == []


# ---------------------------------------------------------------- evidence-summary.json


def _seed_backend_approval(
    world: dict[str, Any], decided: str, invalid: bool = False, commit: str | None = None
) -> None:
    conn = open_store(world["db"])
    repo = SqliteApprovalRepository(conn)
    commit = commit or world["commit"]
    approval_id = repo.add_approval(
        NewApproval(
            decided, "backend", "commit", commit, "tree-" + commit[:7], "박검수", "approved", None
        )  # fmt: skip
    )
    if invalid:
        repo.invalidate(approval_id, decided)
    conn.commit()
    conn.close()


def _seed_gate(
    world: dict[str, Any],
    when: tuple[str, str, str],
    checks: list[tuple[int, str, str]],
    commit: str | None = None,
) -> None:
    """when = (관문, 판정, 시각)."""
    gate, verdict, at = when
    conn = open_store(world["db"])
    n = conn.execute("SELECT count(*) FROM gate_result").fetchone()[0]
    run_id, gate_id = f"run-{gate}-{n}", f"gate-{gate}-{n}"
    conn.execute(
        "INSERT INTO run (id, created_at, run_key, kind, device, commit_sha, started_at, ended_at, "
        "verdict) VALUES (?, ?, ?, 'gate', 'mac', ?, ?, ?, ?)",
        (run_id, at, f"RUN-{gate}-{n}", commit or world["commit"], at, at, verdict),
    )
    conn.execute(
        "INSERT INTO gate_result (id, created_at, run_id, gate, commit_sha, verdict) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (gate_id, at, run_id, gate, commit or world["commit"], verdict),
    )
    for no, name, check_verdict in checks:
        conn.execute(
            "INSERT INTO check_result (id, created_at, gate_result_id, check_no, check_name, "
            "tool, tool_version, verdict, metric, output_path) "
            "VALUES (?, ?, ?, ?, ?, 't', '1', ?, NULL, '/o')",
            (f"chk-{gate_id}-{no}", at, gate_id, no, name, check_verdict),
        )
    conn.commit()
    conn.close()


def _summary(world: dict[str, Any]) -> dict[str, Any]:
    path = _release(world) / "evidence-summary.json"
    return json.loads(_text(path))  # type: ignore[no-any-return]


def test_evidence_summary_basic_fields(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, AC-17.3: schema, project, version, commit, python, created_at."""
    _approve_final(world)
    assert _build(world) == 0
    data = _summary(world)
    assert data["schema"] == "sf.kit-summary.v1"
    assert data["project"] == PKG and data["version"] == "0.1.0"
    assert data["commit"] == world["commit"] and data["python"] == "3.14.2"
    assert data["created_at"] == NOW.isoformat()


def test_evidence_summary_lists_valid_backend_and_final_approvals(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, AC-17.3: backend·final 의 유효한 승인마다 stage·approver·decided_at·commit.
    무효가 된 승인은 넣지 않는다."""
    _seed_backend_approval(world, EARLIER, invalid=True)
    _seed_backend_approval(world, LATER)
    _approve_final(world)
    assert _build(world) == 0
    approvals = _summary(world)["approvals"]
    by_stage = {a["stage"]: a for a in approvals}
    assert sorted(by_stage) == ["backend", "final"] and len(approvals) == 2
    assert by_stage["backend"]["approver"] == "박검수"
    assert by_stage["backend"]["decided_at"] == LATER
    assert by_stage["final"]["approver"] == "이품질"
    assert by_stage["final"]["decided_at"] == NOW.isoformat()
    assert all(a["commit"] == world["commit"] for a in approvals)


def test_evidence_summary_gates_last_pass_of_backend_and_e2e(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, AC-17.3: 대상 커밋의 backend·e2e 관문 마지막 통과마다 gate·run·commit·finished_at·
    checks. 실패한 시도와 다른 커밋의 통과는 넣지 않는다."""
    _seed_gate(world, ("backend", "pass", EARLIER), [(1, "테스트", "pass")])
    _seed_gate(
        world, ("backend", "pass", LATER), [(1, "테스트", "pass"), (2, "커버리지 80", "pass")]
    )
    _seed_gate(world, ("backend", "fail", "2027-02-10T14:00:00+00:00"), [(1, "테스트", "fail")])
    _seed_gate(world, ("e2e", "pass", LATER), [(15, "E2E 시나리오", "pass")])
    _seed_gate(world, ("backend", "pass", LATER), [(1, "테스트", "pass")], commit="f" * 40)
    _approve_final(world)
    assert _build(world) == 0
    gates = {g["gate"]: g for g in _summary(world)["gates"]}
    assert sorted(gates) == ["backend", "e2e"]
    backend = gates["backend"]
    assert backend["commit"] == world["commit"] and backend["finished_at"] == LATER
    assert isinstance(backend["run"], str) and backend["run"]
    assert [(c["no"], c["name"], c["verdict"]) for c in backend["checks"]] == [
        (1, "테스트", "pass"),
        (2, "커버리지 80", "pass"),
    ]
    assert gates["e2e"]["finished_at"] == LATER
    assert [c["no"] for c in gates["e2e"]["checks"]] == [15]


def test_evidence_summary_without_gates_has_empty_lists(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 기록이 없으면 gates·approvals 는 빈 목록이 아니라 키가 있는 채로 (final 만) 나온다."""
    _approve_final(world)
    assert _build(world) == 0
    data = _summary(world)
    assert data["gates"] == []
    assert [a["stage"] for a in data["approvals"]] == ["final"]


def test_evidence_summary_licenses_summary_and_approved_exceptions(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, AC-17.3, BR-28: 라이선스 요약 수와 승인된 예외 목록."""
    world["downloader"].wheels["mpl-lib"] = ("1.0", ["License-Expression: MPL-2.0"])
    _edit(world, "license-allowlist.toml",
          ALLOWLIST + _exception("mpl-lib", "MPL-2.0", "이품질", "2027-02-09"))  # fmt: skip
    _approve_final(world)
    assert _build(world) == 0
    licenses = _summary(world)["licenses"]
    assert licenses["summary"] == {"allowed": 7, "conditional": 1, "approved": 1, "unknown": 0,
                                   "forbidden": 0}  # fmt: skip
    (exception,) = licenses["exceptions"]
    assert exception["license"] == "MPL-2.0" and exception["approved_by"] == "이품질"
    assert exception["approved_on"] == "2027-02-09" and "mpl-lib" in exception["name"]


def test_evidence_summary_has_no_exceptions_by_default(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 예외가 없으면 목록은 비어 있다."""
    _approve_final(world)
    assert _build(world) == 0
    assert _summary(world)["licenses"]["exceptions"] == []


# ---------------------------------------------------------------- SHA256SUMS


def test_release_files_are_listed_in_kit_sha256sums(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28, BR-18: release/ 안 모든 파일이 묶음 SHA256SUMS 에 실제 해시로 들어간다."""
    _with_texts(world, TEXTS)
    _approve_final(world)
    assert _build(world, "--json") == 0
    body = _run_json(capsys)["data"]
    kit = _kit(world)
    listed = dict(
        line.split("  ", 1)[::-1] for line in (kit / "SHA256SUMS").read_text("utf-8").splitlines()
    )
    release_files = {
        p.relative_to(kit).as_posix() for p in (kit / "release").rglob("*") if p.is_file()
    }
    assert {
        "release/THIRD_PARTY_NOTICES.txt",
        "release/README.txt",
        "release/evidence-summary.json",
        "release/licenses/Django-5.2.1.txt",
    } <= release_files
    assert release_files <= set(listed)
    for rel in release_files:
        assert hashlib.sha256((kit / rel).read_bytes()).hexdigest() == listed[rel]
    assert body["sha256"] == hashlib.sha256((kit / "SHA256SUMS").read_bytes()).hexdigest()


# ---------------------------------------------------------------- notices.json 검사


@pytest.mark.parametrize("bad", ["missing", "empty", "number"])
def test_build_kit_notice_without_text_is_refused(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    """T-28, 설계 §2: text 가 없거나 비었거나 문자열이 아닌 항목이 있으면 종료 3."""
    broken = {"name": "htmx", "version": "2.0.11", "license": "0BSD"}
    if bad == "empty":
        broken["text"] = ""
    elif bad == "number":
        broken["text"] = 5  # type: ignore[assignment]
    notices = [NOTICES[0], broken, NOTICES[2]]
    _edit(world, "packaging/notices.json", json.dumps(notices))
    _approve_final(world)
    out = _refused(world, capsys)
    assert "notices.json" in out and "text" in out


def test_build_kit_missing_runtime_wheel_notice_is_refused(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: runtime wheel(Django)이 notices.json 에 없으면 종료 3, `이름 버전`과 안내가 보이고
    묶음 폴더·DB 기록이 남지 않는다."""
    _edit(world, "packaging/notices.json", json.dumps(NOTICES[1:]))
    _approve_final(world)
    out = _refused(world, capsys)
    assert "Django 5.2.1" in out
    assert "packaging/notices.json 에 빠진 항목" in out.splitlines()[-1]


def test_build_kit_runtime_wheel_notice_with_other_version_is_refused(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 이름은 같고 버전이 다르면 빠진 것으로 본다."""
    stale = [{**NOTICES[0], "version": "5.2.0"}, *NOTICES[1:]]
    _edit(world, "packaging/notices.json", json.dumps(stale))
    _approve_final(world)
    out = _refused(world, capsys)
    assert "Django 5.2.1" in out


def test_build_kit_runtime_notice_name_is_compared_normalized(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 이름은 정규화해 비교한다 (대소문자·`-_.` 차이는 같은 이름)."""
    lower = [{**NOTICES[0], "name": "django"}, *NOTICES[1:]]
    _edit(world, "packaging/notices.json", json.dumps(lower))
    _approve_final(world)
    assert _build(world) == 0


def test_build_kit_build_and_gate_wheels_need_no_notice(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: build(pyinstaller·pefile)·gate(pytest) 쓰임 wheel 은 notices.json 에 없어도 된다."""
    _approve_final(world)
    assert _build(world) == 0
    names = {r["name"] for r in json.loads(_text(_kit(world) / "sbom.json"))["components"]}
    assert {"pytest", "pyinstaller", "pefile"} <= names
    assert _count(world, "release") == 1


def test_build_kit_refusal_by_missing_notice_leaves_no_traces(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-28: 멈춘 뒤 release·build_kit·sbom_component 행이 없고 묶음 폴더도 없다."""
    _write(world["root"], "packaging/notices.json", json.dumps([]))
    _commit(world, "empty notices")
    _approve_final(world)
    assert _build(world) == 3
    capsys.readouterr()
    assert not world["out"].exists()
    for table in ("release", "build_kit", "sbom_component"):
        assert _count(world, table) == 0
