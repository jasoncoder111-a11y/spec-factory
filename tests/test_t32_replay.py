"""T-32 `sf replay`: 납품 커밋의 관문을 다시 돌려 납품 당시 판정과 비교 (명령 끝까지).

관련: T-32, F-11, AC-11.1~11.2, NFR-04, SC-07.E1, ERD run(kind=replay), BR-20, 7-cli-spec §5·§6.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 시범 프로젝트와 증거 묶음은
T-29 테스트의 픽스처로 만들고, 관문 도구만 가짜로 바꾼다 (조립 지점 `sf.cli.make_replay_gates`).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from tests import test_t29_evidence_pack as t29
from tests.test_t26_build_kit import PKG, _commit, _git, _write
from tests.test_t29_evidence_pack import SERVICES, SERVICES_TEXT, _load, _pack, _rows

make = t29.make

NAMES = {1: "테스트", 3: "형식·린트", 7: "보안 정적 분석", 15: "외부 연결 금지(실행)", 16: "E2E"}


class FakeGates:
    """ReplayGates 가짜. verdicts 로 검사 번호의 판정을 바꾼다. 나머지는 통과다."""

    def __init__(self, verdicts: dict[int, str] | None = None,
                 problems: tuple[str, ...] = ()) -> None:  # fmt: skip
        self.verdicts = verdicts or {}
        self.missing = problems
        self.asked: list[tuple[int, ...]] = []
        self.e2e_runs = 0
        self.sources: list[Path] = []
        self.services = ""
        self.head = ""

    def _rows(self, out_dir: Path, numbers: Sequence[int]) -> tuple[Any, ...]:
        from sf.release.ports import GateCheckRow

        out_dir.mkdir(parents=True, exist_ok=True)
        rows = []
        for no in numbers:
            file = out_dir / f"check-{no:02d}.txt"
            file.write_text("다시 돌린 원문\n", encoding="utf-8")
            verdict = self.verdicts.get(no, "pass")
            rows.append(
                GateCheckRow(no, NAMES[no], "fake", "2.0", verdict, "다시 잰 값", str(file))
            )
        return tuple(rows)

    def problems(self, src: Path, e2e: bool) -> tuple[str, ...]:
        return self.missing

    def static_checks(self, src: Path, out_dir: Path, numbers: Sequence[int]) -> tuple[Any, ...]:
        self.asked.append(tuple(numbers))
        self.sources.append(src)
        self.services = (src / SERVICES).read_text(encoding="utf-8")
        self.head = _git(src, "rev-parse", "HEAD")
        return self._rows(out_dir, numbers)

    def e2e(self, src: Path, out_dir: Path) -> tuple[Any, ...]:
        self.e2e_runs += 1
        self.sources.append(src)
        return self._rows(out_dir, (15, 16))


@pytest.fixture
def delivered(make: Any, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """증거 묶음까지 만든 시범 릴리스 0.1.0 (backend 3·7, e2e 15·16, build 1·17)."""
    world: dict[str, Any] = make()
    world["pack"] = _pack(world, capsys)
    return world


def _gates(world: dict[str, Any], **options: Any) -> FakeGates:
    gates = FakeGates(**options)
    world["monkeypatch"].setattr(cli, "make_replay_gates", lambda project: gates)
    return gates


def _replay(capsys: pytest.CaptureFixture[str], code: int, *args: str) -> str:
    got = cli.main(["replay", *args])
    out = capsys.readouterr().out
    assert got == code, out
    return out


def _json(capsys: pytest.CaptureFixture[str], code: int, *args: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(_replay(capsys, code, "0.1.0", "--json", *args))
    return body


def _replays(world: dict[str, Any]) -> list[tuple[Any, ...]]:
    return _rows(world, "SELECT commit_sha, verdict, ended_at IS NOT NULL FROM run "
                        "WHERE kind = 'replay'")  # fmt: skip


# ---------------------------------------------------------------- 같은 판정 (AC-11.1)


def test_same_verdicts_exit_0_and_record_replay_run(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-11.1, ERD run: 판정이 같으면 0, run(kind=replay)에 납품 커밋과 pass."""
    _gates(delivered)
    out = _replay(capsys, 0, "0.1.0")
    lines = out.splitlines()
    assert lines[0].startswith(f"sf replay · {PKG} · RUN-")
    assert lines[-1] == "다음: 없음"
    assert "[실패]" not in out
    for gate in ("backend", "e2e", "build"):
        assert any(line.startswith(f"[통과] {gate} ") for line in lines), out
    commit = delivered["releases"]["0.1.0"]["commit"]
    assert _replays(delivered) == [(commit, "pass", 1)]


def test_runs_on_clean_checkout_of_delivery_commit(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """7-cli-spec §5: 납품 커밋을 새 폴더에 꺼낸다. 뒤의 커밋·미커밋 변경은 없고 폴더는 지운다."""
    root = delivered["root"]
    _write(root, SERVICES, "# 릴리스 뒤 커밋\n")
    _commit(delivered, "릴리스 뒤 작업")
    _write(root, SERVICES, "# 커밋하지 않은 변경\n")
    before = _git(root, "status", "--porcelain"), _git(root, "rev-parse", "HEAD")
    gates = _gates(delivered)
    _replay(capsys, 0, "0.1.0")
    assert gates.services == SERVICES_TEXT
    assert gates.head == delivered["releases"]["0.1.0"]["commit"]
    assert root not in gates.sources[0].parents
    assert not any(src.exists() for src in gates.sources)
    assert (_git(root, "status", "--porcelain"), _git(root, "rev-parse", "HEAD")) == before
    assert _git(root, "branch", "--format=%(refname:short)").split() == ["main", "side"]


def test_each_check_runs_once_and_windows_check_is_not_replayed(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """backend·build 의 검사는 번호마다 한 번만 돈다. 검사 17 은 주의로 알린다."""
    gates = _gates(delivered)
    out = _replay(capsys, 0, "0.1.0")
    assert gates.asked == [(1, 3, 7)] and gates.e2e_runs == 1
    (line,) = [ln for ln in out.splitlines() if ln.startswith("[주의]")]
    assert "build 17" in line and "Windows" in line


def test_replay_writes_no_gate_result(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """재현 결과가 승인·증거의 관문 기록으로 쓰이면 안 되므로 gate_result 를 만들지 않는다."""
    count = "SELECT (SELECT count(*) FROM gate_result), (SELECT count(*) FROM check_result)"
    before = _rows(delivered, count)
    _gates(delivered)
    _replay(capsys, 0, "0.1.0")
    assert _rows(delivered, count) == before


def test_other_macbook_without_factory_records(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-11.1: 저장소와 커밋된 evidence/ 만 있는 다른 장비(빈 공장 DB)에서도 돈다."""
    root = delivered["root"]
    _commit(delivered, "증거 묶음")
    clone = delivered["tmp"] / "other" / PKG
    _git(root, "clone", "-q", str(root), str(clone))
    delivered["monkeypatch"].setenv("SF_DB", str(delivered["tmp"] / "other.db"))
    delivered["monkeypatch"].chdir(clone)
    _gates(delivered)
    out = _replay(capsys, 0, "0.1.0")
    assert "공장 DB 에 이 증거 묶음의 기록이 없어" in out
    assert _replays({**delivered, "db": delivered["tmp"] / "other.db"})[0][1] == "pass"


# ---------------------------------------------------------------- 차이 (AC-11.2)


def test_different_verdicts_are_reported_per_check(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-11.2: 차이마다 관문·검사·두 판정·도구 버전·출력 위치를 보이고 종료 1."""
    _gates(delivered, verdicts={7: "fail", 16: "fail"})
    out = _replay(capsys, 1, "0.1.0")
    failed = [ln for ln in out.splitlines() if ln.startswith("[실패]")]
    assert len(failed) == 2
    assert "backend 7" in failed[0] and "납품 당시 통과" in failed[0] and "지금 실패" in failed[0]
    assert "e2e 16" in failed[1]
    assert "bandit 9.8.7 · 높음 0" in out and "fake 2.0 · 다시 잰 값" in out
    assert "check-07.txt" in out
    assert any(line.startswith("[통과] build ") for line in out.splitlines())
    assert not any(line.startswith("[통과] backend ") for line in out.splitlines())
    assert out.splitlines()[-1] == "다음: 차이의 까닭을 출력에서 확인한 뒤 sf replay 0.1.0"
    assert _replays(delivered)[0][1] == "fail"


def test_warn_instead_of_pass_is_a_difference(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-11.1 은 같은 판정이다. 통과가 주의로 바뀐 것도 차이다."""
    _gates(delivered, verdicts={3: "warn"})
    assert "지금 주의" in _replay(capsys, 1, "0.1.0", "--gate", "backend")


def test_json_data_lists_every_check(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """7-cli-spec §6: data 에 검사마다 납품 당시와 지금의 판정이 있고 봉투가 스키마에 맞는다."""
    _gates(delivered, verdicts={7: "fail"})
    body = _json(capsys, 1)
    data = body["data"]
    assert (data["version"], data["same"]) == ("0.1.0", False)
    assert data["commit"] == delivered["releases"]["0.1.0"]["commit"]
    assert data["pack"] == f"evidence/{delivered['pack'].name}"
    assert [(c["gate"], c["check_no"], c["same"]) for c in data["checks"]] == [
        ("backend", 3, True), ("backend", 7, False), ("e2e", 15, True), ("e2e", 16, True),
        ("build", 1, True), ("build", 17, None),
    ]  # fmt: skip
    changed = data["checks"][1]
    assert changed["delivered"] == {
        "verdict": "pass", "tool": "bandit", "tool_version": "9.8.7", "metric": "높음 0",
    }  # fmt: skip
    assert changed["replayed"]["verdict"] == "fail"
    assert (delivered["root"] / changed["replayed"]["output"]).is_file()
    assert data["checks"][-1]["replayed"] is None
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(body, _load(t29.ROOT / "docs" / "7-cli-schema.json"))


# ---------------------------------------------------------------- --gate


@pytest.mark.parametrize(
    ("gate", "asked", "e2e_runs"),
    [("backend", [(3, 7)], 0), ("e2e", [], 1), ("build", [(1,)], 0)],
)
def test_gate_option_replays_only_that_gate(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str],
    gate: str, asked: list[tuple[int, ...]], e2e_runs: int,
) -> None:  # fmt: skip
    """--gate 는 그 관문만 돌린다."""
    gates = _gates(delivered)
    data = _json(capsys, 0, "--gate", gate)["data"]
    assert gates.asked == asked and gates.e2e_runs == e2e_runs
    assert {c["gate"] for c in data["checks"]} == {gate}


def test_gate_without_delivery_record_is_exit_3(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """이슈 관문은 이슈마다 다른 커밋에서 돌아 증거 묶음에 판정이 없다. 견줄 것이 없으면 3."""
    gates = _gates(delivered)
    out = _replay(capsys, 3, "0.1.0", "--gate", "issue")
    assert "[실패]" in out and "issue" in out
    assert gates.asked == [] and _replays(delivered) == []


def test_unknown_gate_is_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """모르는 관문 이름은 사용 오류 3."""
    _replay(capsys, 3, "0.1.0", "--gate", "windows")


# ---------------------------------------------------------------- 멈추는 경우


def test_unknown_release_is_exit_3_and_lists_versions(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """증거 묶음이 없는 버전은 3. 있는 버전을 보여 준다."""
    _gates(delivered)
    out = _replay(capsys, 3, "9.9.9")
    assert "9.9.9" in out and "0.1.0" in out
    assert _replays(delivered) == []


def test_release_without_any_pack_is_exit_3(
    make: Any, capsys: pytest.CaptureFixture[str]
) -> None:  # fmt: skip
    """evidence/ 가 없으면 3 이고 sf evidence 를 안내한다."""
    world = make()
    _gates(world)
    assert "sf evidence" in _replay(capsys, 3, "0.1.0").splitlines()[-1]


def test_same_version_in_two_packs_is_exit_3(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """어느 것이 납품 기록인지 알 수 없으면 고르지 않고 멈춘다."""
    pack = delivered["pack"]
    shutil.copytree(pack, pack.with_name("RUN-20270101-99"))
    _gates(delivered)
    assert "RUN-20270101-99" in _replay(capsys, 3, "0.1.0")


@pytest.mark.parametrize("name", ["analysis/checks.json", "reproduction.yaml"])
def test_altered_delivery_record_is_exit_1(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """납품 당시 기록이 바뀌었으면 견주지 않고 1."""
    path = delivered["pack"] / name
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    gates = _gates(delivered)
    assert "해시" in _replay(capsys, 1, "0.1.0")
    assert gates.asked == [] and _replays(delivered) == []


def test_unreadable_reproduction_is_exit_1(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """재현 정보가 깨졌으면 까닭을 보이고 1 (예외로 끝나지 않는다)."""
    (delivered["pack"] / "reproduction.yaml").write_text("version: 0.1.0\n", encoding="utf-8")
    _gates(delivered)
    assert "재현 정보" in _replay(capsys, 1, "0.1.0")


def test_resealed_pack_differs_from_factory_db(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """목록까지 고쳐 써도 공장 DB 의 묶음 해시와 다르면 1."""
    sums = delivered["pack"] / "SHA256SUMS"
    sums.write_text(sums.read_text(encoding="utf-8") + f"{'0' * 64}  extra\n", encoding="utf-8")
    _gates(delivered)
    assert "공장 DB" in _replay(capsys, 1, "0.1.0")


def test_missing_commit_is_exit_3(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:  # fmt: skip
    """납품 커밋이 없는 저장소면 3."""
    root = delivered["root"]
    shutil.rmtree(root / ".git")
    _git(root, "init", "-q", "-b", "main")
    _gates(delivered)
    out = _replay(capsys, 3, "0.1.0")
    assert delivered["releases"]["0.1.0"]["commit"][:12] in out


def test_missing_tools_are_exit_3_not_a_difference(
    delivered: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """이 장비에 가상환경이 없는 것을 판정 차이로 보고하지 않는다."""
    gates = _gates(delivered, problems=("backend 가상환경이 없습니다",))
    out = _replay(capsys, 3, "0.1.0")
    assert "backend 가상환경이 없습니다" in out
    assert gates.asked == [] and _replays(delivered) == []
