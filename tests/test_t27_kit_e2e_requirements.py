"""T-27 `sf build-kit` 요구 파일 보완 테스트: e2e/requirements.txt (쓰임 gate).

관련: T-27, F-15, AC-15.2, BR-18, 7-cli-spec §5, PRD §7.1. 설계: sf-pilot/t27-design.md §1.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 기존 T-26 테스트(요구 파일 5개)는
고치지 않았고, 구현 때 T-26 의 world 픽스처에 e2e/requirements.txt 를 더했다.

구현이 맞춰야 할 것
    `sf build-kit` 의 요구 파일이 6개가 된다: 기존 5개 + e2e/requirements.txt.
    - 없으면 종료 3, 아무것도 만들지 않고, 출력에 "e2e/requirements.txt" 를 나열한다.
    - 있으면 그 고정 줄이 pip download 에 넘기는 목록(downloader.download 의 requirements 글)과
      requirements.lock.txt, sbom.json 에 들어가고 쓰임(use)은 "gate" 다
      (runtime > build > gate 우선순위는 그대로).
    - 묶음의 src/ 에 e2e/ 가 들어 있다 (추적 파일이므로 이미 그렇다).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.store import open_store
from tests.test_t26_build_kit import (
    ALLOWLIST,
    BASE,
    BUILD,
    DEV,
    NOTICES,
    NOW,
    PKG,
    PS1,
    README_TEMPLATE,
    SF_TOML,
    FakeDownloader,
    FakeFetcher,
    _approve_final,
    _commit,
    _git,
    _write,
)

E2E_REQ = "# e2e 의존성\nplaywright==1.66.1\n"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db = tmp_path / "state" / "factory.db"
    monkeypatch.setenv("SF_DB", str(db))
    monkeypatch.setenv("SF_APPROVER", "이품질")
    monkeypatch.setenv("SF_CACHE_DIR", str(tmp_path / "cache"))
    root = tmp_path / "work" / PKG
    root.mkdir(parents=True)
    _write(root, "sf.toml", SF_TOML)
    _write(root, "backend/manage.py", "# 백엔드\n")
    _write(root, "backend/requirements/base.txt", BASE)
    _write(root, "backend/requirements/dev.txt", DEV)
    _write(root, "e2e/requirements.txt", E2E_REQ)
    _write(root, "e2e/test_sc01.py", "# 시나리오\n")
    _write(root, "packaging/requirements-build.txt", BUILD)
    _write(root, "packaging/build.ps1", PS1)
    _write(root, "packaging/docs/README.txt", README_TEMPLATE)
    _write(root, "packaging/notices.json", json.dumps(NOTICES))
    _write(root, "frontend/static/htmx.js", "// htmx\n")
    _write(root, "license-allowlist.toml", ALLOWLIST)
    _git(root, "init", "-q", "-b", "main")
    world: dict[str, Any] = {"root": root, "db": db, "out": tmp_path / "out" / "kit"}
    _commit(world, "initial")
    conn = open_store(db)
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES ('p1', ?, ?, '/w')",
        (NOW.isoformat(), PKG),
    )
    conn.commit()
    conn.close()
    world["downloader"] = FakeDownloader()
    world["downloader"].wheels["playwright"] = ("1.66.1", ["License-Expression: MIT"])
    world["fetcher"] = FakeFetcher()
    monkeypatch.chdir(root)
    monkeypatch.setattr(cli, "make_wheel_downloader", lambda: world["downloader"])
    monkeypatch.setattr(cli, "make_python_fetcher", lambda: world["fetcher"])
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    return world


def _build(world: dict[str, Any], *args: str) -> int:
    return cli.main(["build-kit", "--out", str(world["out"]), *args])


def _count(world: dict[str, Any], table: str) -> int:
    conn = open_store(world["db"])
    try:
        return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def test_build_kit_requires_e2e_requirements_file(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, 설계 §1: e2e/requirements.txt 가 없으면 종료 3, 나열, 아무것도 만들지 않는다."""
    (world["root"] / "e2e" / "requirements.txt").unlink()
    _commit(world, "remove")
    _approve_final(world)
    assert _build(world) == 3
    out = capsys.readouterr().out
    assert "e2e/requirements.txt" in out
    assert out.splitlines()[-1].startswith("다음: ")
    assert not world["out"].exists()
    assert _count(world, "release") == 0 and _count(world, "build_kit") == 0
    assert world["downloader"].calls == []


def test_build_kit_lists_e2e_requirements_with_other_missing_files(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27: 다른 요구 파일과 함께 없으면 모두 나열한다."""
    (world["root"] / "e2e" / "requirements.txt").unlink()
    (world["root"] / "backend" / "requirements" / "dev.txt").unlink()
    _commit(world, "remove")
    _approve_final(world)
    assert _build(world) == 3
    out = capsys.readouterr().out
    assert "e2e/requirements.txt" in out and "backend/requirements/dev.txt" in out


def test_build_kit_passes_e2e_pins_to_pip_download(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27, AC-15.2, BR-18: e2e 의 고정 줄이 pip download 목록에 들어간다."""
    _approve_final(world)
    assert _build(world) == 0
    calls = world["downloader"].calls
    assert len(calls) == 1
    assert "playwright==1.66.1" in calls[0]["text"].splitlines()


def test_build_kit_e2e_requirement_is_gate_use_in_lock_and_sbom(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27: e2e 의존성은 쓰임 gate 로 sbom.json·requirements.lock.txt 에 들어간다."""
    _approve_final(world)
    assert _build(world) == 0
    kit: Path = world["out"]
    sbom = json.loads((kit / "sbom.json").read_text(encoding="utf-8"))
    by_name = {c["name"]: c for c in sbom["components"]}
    assert by_name["playwright"]["use"] == "gate"
    assert by_name["playwright"]["source"] == "wheel"
    lock = (kit / "requirements.lock.txt").read_text(encoding="utf-8")
    assert "playwright==1.66.1 --hash=sha256:" in lock
    assert (kit / "src" / "e2e" / "test_sc01.py").is_file()


def test_build_kit_e2e_use_loses_to_runtime_when_pin_is_shared(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-27: 같은 이름이 base.txt 에도 있으면 runtime 이 이긴다 (우선순위 유지)."""
    (world["root"] / "e2e" / "requirements.txt").write_text(
        E2E_REQ + "Django==5.2.1\n", encoding="utf-8"
    )
    _commit(world, "share django")
    _approve_final(world)
    assert _build(world) == 0
    sbom = json.loads((world["out"] / "sbom.json").read_text(encoding="utf-8"))
    uses = {c["name"]: c["use"] for c in sbom["components"]}
    assert uses["Django"] == "runtime" and uses["playwright"] == "gate"
