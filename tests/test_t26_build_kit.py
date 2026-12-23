"""T-26 `sf build-kit` 명령 테스트: 선행 조건, 묶음 생성, 라이선스 멈춤, 캐시, 출력, 템플릿.

관련: T-26, F-15, AC-15.6, BR-17, BR-18, BR-28, NFR-08, A-05, 7-cli-spec §5. 설계:
sf-pilot/t26-design.md.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다. 순수 규칙·어댑터는
test_t26_kit_rules.py.

구현이 맞춰야 할 인터페이스 (순수 규칙의 것은 test_t26_kit_rules.py 머리 참고)
=========================================================================

명령 `sf build-kit [--version x.y.z] [--out 경로]`, 이름 "build-kit"
    `sf/cli/build_kit.py`: run_build_kit(report, project, conn, options) /
    render_build_kit(report, verbose)
    `sf/cli/__init__.py` 의 조립 지점(테스트가 monkeypatch 로 바꾼다):
        make_wheel_downloader() -> WheelDownloader      기본 PipWheelDownloader()
        make_python_fetcher()   -> PythonFetcher        기본 PythonOrgFetcher()
    공장 캐시: 환경 변수 SF_CACHE_DIR, 없으면 ~/.cache/specfactory. Python 설치 파일은
    <캐시>/python/python-<ver>-amd64.exe, pip 캐시는 <캐시>/pip.
    downloader.download(requirements, dest, python, cache_dir): requirements 는 거른
    목록(이름==버전 줄),
    dest = <묶음>/wheelhouse, python = "x.y.z", cache_dir = 캐시 루트.

선행 조건(종료 3, 아무 파일·DB 행·다운로드도 만들지 않음. 묶음·run 기록 폴더 .sf/ 는 제외)
    final 승인(유효·HEAD·마지막 결정이 승인), 커밋 안 된 변경(.sf/ build-kit/ 제외), sf.toml
    [build] python
    x.y.z, 버전(--version 또는 [project] version, x.y.z 꼴), 요구 파일 5개, notices.json, 고정 안 된
    요구 줄, 모르는 표지, 내려받기 실패(묶음 폴더는 지움, .sf/runs/<ID>/build-kit/ 에 출력 보관),
    고정되지 않은 간접 의존성, 같은 프로젝트·버전의 release 가 이미 있음(설계에 없어 정함).

묶음 <out>/ (기본 <프로젝트>/build-kit/<RUN-ID>/)
    src/ wheelhouse/ requirements.lock.txt python-<py>-amd64.exe build.ps1 sbom.json SHA256SUMS
    sbom.json: {"commit","version","python","components":[{name,version,license,metadata_license,
    source,use,verdict,approved_by}], "summary":{allowed,conditional,approved,unknown,forbidden}}
    use: 요구 파일이 runtime(base.txt) > build(requirements-build.txt) > gate(dev.txt) 순으로
    정한다.
    notices.json 의 화면 자원·글꼴은 use=runtime, 생성 코드 1행은 이름이 프로젝트 이름, 버전이
    묶음 버전.
    wheel 이 아닌 notices 항목 = wheelhouse 에 같은 이름(정규화)의 wheel 이 없는 항목.
멈춤(종료 1 금지, 2 불명·승인 없는 조건부): 묶음 폴더 없음, .sf/runs/<ID>/build-kit/sbom.json
있음, DB 에
    release·build_kit·sbom_component 없음.
--json data: commit, version, python, kit, sha256, wheels, components[...], summary{allowed,
conditional,
    approved, unknown, forbidden}. 다음 할 일(0): "USB 로 옮겨 Windows 에서 build.ps1 -Kit <경로>".
"""

from __future__ import annotations

import hashlib
import io
import json
import tomllib
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import sf.cli as cli
from sf.adapters.process import run_in
from sf.adapters.store import SqliteApprovalRepository, open_store
from sf.approval.ports import NewApproval
from sf.release.ports import DownloadFailed

PKG = "edu-record"
NOW = datetime(2027, 2, 10, 12, 0, tzinfo=UTC)
TEMPLATES = Path(__file__).resolve().parents[1] / "templates" / "project"

SF_TOML = f"""[project]
name = "{PKG}"
version = "0.1.0"

[build]
python = "3.14.2"
"""
BASE = "Django==5.2.1\n"
DEV = "-r base.txt\npytest==8.0.0\n"
BUILD = (
    "-r ../backend/requirements/base.txt\n"
    "pyinstaller==6.0.0\n"
    'macholib==1.16.4; sys_platform == "darwin"\n'
    'pefile==2024.8.26; sys_platform == "win32"\n'
)
ALLOWLIST = 'allowed = ["MIT"]\n'
NOTICES = [
    {"name": "Django", "version": "5.2.1", "license": "BSD-3-Clause", "text": "t"},
    {"name": "htmx", "version": "2.0.11", "license": "0BSD", "text": "t"},
    {"name": "Pretendard", "version": "1.3.9", "license": "OFL-1.1", "text": "t"},
]
PS1 = "# 빌드 스크립트 자리\n"
# T-28: 요구 파일에 packaging/docs/README.txt 가 더해졌다 (설치·사용 설명서 틀).
README_TEMPLATE = "설명서 @PROJECT@ @VERSION@ 커밋 @COMMIT@ Python @PYTHON@ 모름 @UNKNOWN@\n"


def _wheel_bytes(name: str, version: str, headers: list[str]) -> bytes:
    """METADATA 가 든 작은 wheel(zip). 시각은 고정."""
    dist = f"{name.replace('-', '_')}-{version}.dist-info"
    meta = f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n" + "\n".join(headers) + "\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo(f"{dist}/METADATA", (2027, 1, 1, 0, 0, 0)), meta)
        z.writestr(zipfile.ZipInfo(f"{name}/__init__.py", (2027, 1, 1, 0, 0, 0)), "")
    return buf.getvalue()


def _default_wheels() -> dict[str, tuple[str, list[str]]]:
    return {
        "Django": ("5.2.1", ["License-Expression: BSD-3-Clause"]),
        "pytest": ("8.0.0", ["Classifier: License :: OSI Approved :: MIT License"]),
        "pyinstaller": ("6.0.0", ["License: MIT License"]),
        "pefile": ("2024.8.26", ["License-Expression: MIT"]),
    }


class FakeDownloader:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.wheels = _default_wheels()
        self.fail: str | None = None

    def download(self, requirements: Path, dest: Path, python: str, cache_dir: Path) -> None:
        self.calls.append({"text": requirements.read_text(encoding="utf-8"), "dest": dest,
                           "python": python, "cache": cache_dir})  # fmt: skip
        if self.fail:
            raise DownloadFailed(self.fail)
        dest.mkdir(parents=True, exist_ok=True)
        for name, (version, headers) in self.wheels.items():
            file = f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
            (dest / file).write_bytes(_wheel_bytes(name, version, headers))


class FakeFetcher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Path]] = []
        self.fail = False

    def fetch(self, version: str, dest: Path) -> None:
        self.calls.append((version, dest))
        if self.fail:
            raise DownloadFailed("python.org 연결 안 됨")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"MZ fake python installer " + version.encode())


def _git(root: Path, *args: str) -> str:
    return run_in(["git", "-c", "user.email=sf@example.invalid", "-c", "user.name=sf", *args],
                  root).stdout.strip()  # fmt: skip


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit(world: dict[str, Any], message: str = "change") -> str:
    _git(world["root"], "add", "-A")
    _git(world["root"], "commit", "-qm", message)
    world["commit"] = _git(world["root"], "rev-parse", "HEAD")
    return str(world["commit"])


def _edit(world: dict[str, Any], rel: str, text: str) -> str:
    _write(world["root"], rel, text)
    return _commit(world, f"edit {rel}")


def _remove(world: dict[str, Any], rel: str) -> str:
    (world["root"] / rel).unlink()
    return _commit(world, f"remove {rel}")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db = tmp_path / "state" / "factory.db"
    cache = tmp_path / "cache"
    monkeypatch.setenv("SF_DB", str(db))
    monkeypatch.setenv("SF_APPROVER", "이품질")
    monkeypatch.setenv("SF_CACHE_DIR", str(cache))
    root = tmp_path / "work" / PKG
    root.mkdir(parents=True)
    _write(root, "sf.toml", SF_TOML)
    _write(root, "backend/manage.py", "# 백엔드\n")
    _write(root, "backend/requirements/base.txt", BASE)
    _write(root, "backend/requirements/dev.txt", DEV)
    _write(root, "packaging/requirements-build.txt", BUILD)
    # T-27: 요구 파일에 e2e/requirements.txt 가 더해졌다. 이 시험에서는 고정 줄 없이 둔다.
    _write(root, "e2e/requirements.txt", "# e2e 의존성 (이 시험에서는 비움)\n")
    _write(root, "packaging/build.ps1", PS1)
    _write(root, "packaging/docs/README.txt", README_TEMPLATE)
    _write(root, "packaging/notices.json", json.dumps(NOTICES))
    _write(root, "frontend/static/htmx.js", "// htmx\n")
    _write(root, "license-allowlist.toml", ALLOWLIST)
    _write(root, ".gitignore", "*.log\n")
    _git(root, "init", "-q", "-b", "main")
    world: dict[str, Any] = {
        "root": root,
        "db": db,
        "cache": cache,
        "out": tmp_path / "out" / "kit",
    }
    _commit(world, "initial")
    _write(root, "junk.log", "추적하지 않는 파일\n")
    conn = open_store(db)
    conn.execute(
        "INSERT INTO spec_package (id, created_at, name, root_path) VALUES ('p1', ?, ?, '/w')",
        (NOW.isoformat(), PKG),
    )
    conn.commit()
    conn.close()
    world["downloader"] = FakeDownloader()
    world["fetcher"] = FakeFetcher()
    monkeypatch.chdir(root)
    monkeypatch.setattr(cli, "make_wheel_downloader", lambda: world["downloader"])
    monkeypatch.setattr(cli, "make_python_fetcher", lambda: world["fetcher"])
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    return world


def _approve_final(
    world: dict[str, Any],
    commit: str | None = None,
    decision: str = "approved",
    invalid: bool = False,
) -> str:
    commit = commit or world["commit"]
    conn = open_store(world["db"])
    repo = SqliteApprovalRepository(conn)
    reason = None if decision == "approved" else "반려 사유"  # BR-15: 반려에는 사유 (DB CHECK)
    approval_id = repo.add_approval(NewApproval(NOW.isoformat(), "final", "commit", commit, commit,
                                                "이품질", decision, reason))  # fmt: skip
    if invalid:
        repo.invalidate(approval_id, NOW.isoformat())
    conn.commit()
    conn.close()
    return approval_id


def _count(world: dict[str, Any], table: str) -> int:
    conn = open_store(world["db"])
    try:
        return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def _build(world: dict[str, Any], *args: str, out: bool = True) -> int:
    extra = ["--out", str(world["out"])] if out else []
    return cli.main(["build-kit", *extra, *args])


def _run_json(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    return json.loads(capsys.readouterr().out)  # type: ignore[no-any-return]


def _sbom_record(world: dict[str, Any]) -> dict[str, Any]:
    found = list((world["root"] / ".sf" / "runs").glob("RUN-*/build-kit/sbom.json"))
    assert len(found) == 1
    return json.loads(found[0].read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _refused(world: dict[str, Any], capsys: pytest.CaptureFixture[str], *args: str) -> str:
    """종료 3, 아무것도 만들지 않음(묶음·release·build_kit·내려받기 없음)을 확인하고 출력을
    돌려준다."""
    assert _build(world, *args) == 3
    out = capsys.readouterr().out
    assert not world["out"].exists() and not (world["root"] / "build-kit").exists()
    assert _count(world, "release") == 0 and _count(world, "build_kit") == 0
    assert _count(world, "sbom_component") == 0
    assert out.splitlines()[-1].startswith("다음: ")
    return out


# ---------------------------------------------------------------- 선행 조건: final 승인


def test_build_kit_without_final_approval(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-17: final 승인이 없으면 거부, 다음 할 일에 sf approve final."""
    out = _refused(world, capsys)
    assert "final 승인" in out
    assert "sf approve final" in out.splitlines()[-1]
    assert world["downloader"].calls == [] and world["fetcher"].calls == []


def test_build_kit_with_invalidated_final_approval(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-17: 무효가 된 final 승인은 승인이 아니다."""
    _approve_final(world, invalid=True)
    out = _refused(world, capsys)
    assert "무효" in out and "sf approve final" in out.splitlines()[-1]


def test_build_kit_final_approval_for_other_commit(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-17: 다른 커밋에 대한 승인은 소용없다."""
    _approve_final(world)
    _edit(world, "backend/manage.py", "# 바뀜\n")
    out = _refused(world, capsys)
    assert "final 승인" in out and "sf approve final" in out.splitlines()[-1]


def test_build_kit_last_final_decision_rejected(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-17: 같은 커밋에서 승인 뒤 반려했다면 마지막 결정이 반려라 거부."""
    _approve_final(world)
    _approve_final(world, decision="rejected")
    out = _refused(world, capsys)
    assert "반려" in out and "sf approve final" in out.splitlines()[-1]


def test_build_kit_uncommitted_changes(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: 커밋 안 된 변경이 있으면 거부."""
    _approve_final(world)
    _write(world["root"], "backend/scratch.txt", "임시\n")
    out = _refused(world, capsys)
    assert "커밋하지 않은 변경" in out and "backend/scratch.txt" in out


# ---------------------------------------------------------------- 선행 조건: 설정·파일


def test_build_kit_requires_build_python(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §1: [build] python 이 없으면 종료 3과 안내."""
    _edit(world, "sf.toml", f'[project]\nname = "{PKG}"\nversion = "0.1.0"\n')
    _approve_final(world)
    out = _refused(world, capsys)
    assert "[build] python" in out


@pytest.mark.parametrize("value", ["3.14", "3.14.2rc1", "latest", "3"])
def test_build_kit_rejects_malformed_build_python(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], value: str
) -> None:
    """T-26: [build] python 은 정확한 x.y.z 꼴이어야 한다."""
    _edit(world, "sf.toml", SF_TOML.replace("3.14.2", value))
    _approve_final(world)
    out = _refused(world, capsys)
    assert "[build] python" in out and value in out


def test_build_kit_requires_version(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: 버전이 --version 에도 sf.toml 에도 없으면 종료 3."""
    _edit(world, "sf.toml", SF_TOML.replace('version = "0.1.0"\n', ""))
    _approve_final(world)
    out = _refused(world, capsys)
    assert "버전" in out and "--version" in out


def test_build_kit_rejects_malformed_version_option(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: --version 도 x.y.z 꼴이어야 한다."""
    _approve_final(world)
    out = _refused(world, capsys, "--version", "v1")
    assert "버전" in out and "v1" in out


@pytest.mark.parametrize(
    "missing",
    [
        ["backend/requirements/base.txt"],
        ["backend/requirements/dev.txt"],
        ["packaging/requirements-build.txt"],
        ["packaging/build.ps1"],
        ["license-allowlist.toml"],
        ["backend/requirements/dev.txt", "packaging/build.ps1"],
    ],
)
def test_build_kit_requires_input_files(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], missing: list[str]
) -> None:
    """T-26: 요구 파일이 없으면 종료 3, 없는 것을 모두 나열."""
    for rel in missing:
        (world["root"] / rel).unlink()
    _commit(world, "remove")
    _approve_final(world)
    out = _refused(world, capsys)
    assert all(rel in out for rel in missing)


@pytest.mark.parametrize("state", ["missing", "broken"])
def test_build_kit_notices_missing_or_broken(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], state: str
) -> None:
    """T-26: notices.json 이 없거나 깨졌으면 종료 3."""
    if state == "missing":
        _remove(world, "packaging/notices.json")
    else:
        _edit(world, "packaging/notices.json", "{깨진 json")
    _approve_final(world)
    out = _refused(world, capsys)
    assert "notices.json" in out
    assert world["downloader"].calls == []


@pytest.mark.parametrize("line", ["Django>=5.2", "Django"])
def test_build_kit_unpinned_requirement(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], line: str
) -> None:
    """T-26, BR-18: == 정확 고정이 아닌 요구 줄이면 종료 3, 내려받지 않는다."""
    _edit(world, "backend/requirements/base.txt", f"{line}\n")
    _approve_final(world)
    out = _refused(world, capsys)
    assert line in out
    assert world["downloader"].calls == []


def test_build_kit_unknown_marker_variable(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: 모르는 표지 변수는 종료 3."""
    _edit(world, "backend/requirements/base.txt", 'Django==5.2.1; nothing_known == "x"\n')
    _approve_final(world)
    out = _refused(world, capsys)
    assert "nothing_known" in out and world["downloader"].calls == []


def test_build_kit_release_version_already_exists(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: 같은 버전의 release 가 이미 있으면 종료 3 (UNIQUE(package, version), 설계에 없어
    정함)."""
    _approve_final(world)
    assert _build(world) == 0
    capsys.readouterr()
    world["downloader"].calls.clear()
    other = world["out"].parent / "second"
    assert cli.main(["build-kit", "--out", str(other)]) == 3
    out = capsys.readouterr().out
    assert "0.1.0" in out and "이미" in out
    assert not other.exists() and world["downloader"].calls == []
    assert _count(world, "release") == 1


# ---------------------------------------------------------------- 내려받기 실패


def test_build_kit_wheel_download_failure(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, A-05: wheel 받기 실패는 종료 3, pip 출력 마지막 줄과 A-05 대처, 묶음 없음, 출력
    보관."""
    world["downloader"].fail = "ERROR: No matching distribution found for fooz"
    _approve_final(world)
    out = _refused(world, capsys)
    assert "No matching distribution found for fooz" in out and "A-05" in out
    assert any((world["root"] / ".sf" / "runs").glob("RUN-*/build-kit/*"))


def test_build_kit_python_installer_download_failure(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: Python 설치 파일 받기 실패는 종료 3, 아무것도 남기지 않는다."""
    world["fetcher"].fail = True
    _approve_final(world)
    out = _refused(world, capsys)
    assert "python.org 연결 안 됨" in out


def test_build_kit_missing_transitive_dependency(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-18: wheel 이 요구하는데 wheelhouse 에 없는 간접 의존성은 종료 3."""
    wheels = world["downloader"].wheels
    wheels["Django"] = ("5.2.1", [
        "License-Expression: BSD-3-Clause",
        "Requires-Dist: asgiref (>=3.8,<4)",
        "Requires-Dist: tzdata; sys_platform == 'win32'",
        "Requires-Dist: colorama; sys_platform == 'darwin'",
        "Requires-Dist: argon2-cffi; extra == 'argon2'",
        "Requires-Dist: pytest>=7",
    ])  # fmt: skip
    _approve_final(world)
    out = _refused(world, capsys)
    assert "고정되지 않은 간접 의존성" in out
    assert "asgiref" in out and "tzdata" in out
    assert "colorama" not in out and "argon2" not in out


def test_build_kit_transitive_present_is_fine(world: dict[str, Any]) -> None:
    """T-26: 필요한 이름이 wheelhouse 에 있으면(정규화 비교) 통과."""
    world["downloader"].wheels["pytest"] = ("8.0.0", [
        "Classifier: License :: OSI Approved :: MIT License",
        "Requires-Dist: Django>=5",
        "Requires-Dist: colorama; sys_platform == 'darwin'",
    ])  # fmt: skip
    _approve_final(world)
    assert _build(world) == 0


# ---------------------------------------------------------------- 정상 생성


def _make_kit(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    _approve_final(world)
    assert _build(world, "--json") == 0
    return _run_json(capsys)


def test_build_kit_creates_layout(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, F-15, PRD §7.1: 묶음 배치. src/ 는 추적 파일만."""
    _make_kit(world, capsys)
    kit: Path = world["out"]
    names = {p.name for p in kit.iterdir()}
    assert names == {"src", "wheelhouse", "requirements.lock.txt", "python-3.14.2-amd64.exe",
                     "build.ps1", "sbom.json", "SHA256SUMS", "release"}  # fmt: skip
    assert (kit / "src" / "backend" / "manage.py").is_file()
    assert (kit / "src" / "frontend" / "static" / "htmx.js").is_file()
    assert (kit / "src" / "sf.toml").read_text(encoding="utf-8") == SF_TOML
    assert not (kit / "src" / "junk.log").exists()
    assert not (kit / "src" / ".git").exists() and not (kit / "src" / ".sf").exists()
    assert (kit / "build.ps1").read_text(encoding="utf-8") == PS1
    assert (kit / "build.ps1").read_bytes() == (
        kit / "src" / "packaging" / "build.ps1"
    ).read_bytes()
    assert (kit / "python-3.14.2-amd64.exe").read_bytes() == b"MZ fake python installer 3.14.2"
    assert len(list((kit / "wheelhouse").glob("*.whl"))) == 4


def test_build_kit_downloads_filtered_list_for_target(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-18: 공장이 표지를 평가해 거른 목록으로 받는다(darwin 전용 빠짐, win32 전용
    들어감)."""
    _make_kit(world, capsys)
    (call,) = world["downloader"].calls
    lines = {ln.strip() for ln in call["text"].splitlines() if ln.strip()}
    assert lines == {"Django==5.2.1", "pytest==8.0.0", "pyinstaller==6.0.0", "pefile==2024.8.26"}
    assert call["python"] == "3.14.2"
    assert call["dest"] == world["out"] / "wheelhouse"
    assert call["cache"] == world["cache"]


def test_build_kit_sha256sums_match_files(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-18: SHA256SUMS 는 자기 자신을 뺀 모든 파일의 실제 해시와 일치, 정렬된 슬래시
    경로."""
    _make_kit(world, capsys)
    kit: Path = world["out"]
    lines = (kit / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    listed = {}
    for line in lines:
        digest, path = line.split("  ", 1)
        listed[path] = digest
        assert "\\" not in path
        assert hashlib.sha256((kit / path).read_bytes()).hexdigest() == digest
    on_disk = {p.relative_to(kit).as_posix() for p in kit.rglob("*") if p.is_file()}
    assert set(listed) == on_disk - {"SHA256SUMS"}
    assert [ln.split("  ", 1)[1] for ln in lines] == sorted(listed)
    assert "src/backend/manage.py" in listed and "sbom.json" in listed


def test_build_kit_requirements_lock_has_hashes(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-18: requirements.lock.txt 는 wheel 마다 이름==버전 --hash=sha256:해시."""
    _make_kit(world, capsys)
    kit: Path = world["out"]
    lock = (kit / "requirements.lock.txt").read_text(encoding="utf-8").splitlines()
    assert len(lock) == 4
    by_name = {}
    for line in lock:
        spec, hash_part = line.split(" --hash=sha256:")
        by_name[spec] = hash_part
    wheel = kit / "wheelhouse" / "Django-5.2.1-py3-none-any.whl"
    assert by_name["Django==5.2.1"] == hashlib.sha256(wheel.read_bytes()).hexdigest()
    assert set(by_name) == {"Django==5.2.1", "pytest==8.0.0", "pyinstaller==6.0.0",
                            "pefile==2024.8.26"}  # fmt: skip


def test_build_kit_records_release_kit_and_components(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, F-15: release·build_kit·sbom_component 기록 (한 묶음)."""
    approval_id = _approve_final(world)
    assert _build(world) == 0
    kit: Path = world["out"]
    conn = open_store(world["db"])
    try:
        release = conn.execute(
            "SELECT package_id, version, commit_sha, final_approval_id, status FROM release"
        ).fetchall()
        assert release == [("p1", "0.1.0", world["commit"], approval_id, "kit_created")]
        row = conn.execute(
            "SELECT path, sha256, python_version, wheel_count FROM build_kit"
        ).fetchone()
        assert row == (str(kit), hashlib.sha256((kit / "SHA256SUMS").read_bytes()).hexdigest(),
                       "3.14.2", 4)  # fmt: skip
        comps = {
            r[0]: r[1:]
            for r in conn.execute(
                "SELECT name, version, license, source, verdict FROM sbom_component"
            )
        }
    finally:
        conn.close()
    assert comps == {
        "Django": ("5.2.1", "BSD-3-Clause", "wheel", "allowed"),
        "pytest": ("8.0.0", "MIT License", "wheel", "allowed"),
        "pyinstaller": ("6.0.0", "MIT License", "wheel", "allowed"),
        "pefile": ("2024.8.26", "MIT", "wheel", "allowed"),
        "htmx": ("2.0.11", "0BSD", "static_asset", "allowed"),
        "Pretendard": ("1.3.9", "OFL-1.1", "font", "allowed"),
        PKG: ("0.1.0", "자체 코드", "generated_code", "allowed"),
    }


def test_build_kit_sbom_json_has_use_per_component(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §0: 쓰임(runtime 실행 > build > gate 관문 도구)이 sbom.json 에 표시된다."""
    _make_kit(world, capsys)
    sbom = json.loads((world["out"] / "sbom.json").read_text(encoding="utf-8"))
    assert sbom["commit"] == world["commit"] and sbom["version"] == "0.1.0"
    assert sbom["python"] == "3.14.2"
    by_name = {c["name"]: c for c in sbom["components"]}
    assert {n: c["use"] for n, c in by_name.items()} == {
        "Django": "runtime", "pytest": "gate", "pyinstaller": "build", "pefile": "build",
        "htmx": "runtime", "Pretendard": "runtime", PKG: "runtime",
    }  # fmt: skip
    assert by_name["Pretendard"]["source"] == "font"
    assert by_name[PKG]["source"] == "generated_code" and by_name[PKG]["license"] == "자체 코드"
    assert all({"name", "version", "license", "source", "use", "verdict", "approved_by"}
               <= set(c) for c in by_name.values())  # fmt: skip
    assert sbom["summary"] == {"allowed": 7, "conditional": 0, "approved": 0, "unknown": 0,
                               "forbidden": 0}  # fmt: skip


def test_build_kit_default_out_is_project_build_kit_run_id(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: --out 이 없으면 <프로젝트>/build-kit/<RUN-ID>/ 이고, 다음 실행의 변경 검사에서
    빠진다."""
    _approve_final(world)
    assert _build(world, "--json", out=False) == 0
    data = _run_json(capsys)
    kit = world["root"] / "build-kit" / data["run_id"]
    assert data["data"]["kit"] == str(kit) and (kit / "SHA256SUMS").is_file()
    # 묶음과 .sf/ 는 추적 밖이어도 '커밋 안 된 변경'이 아니다: 다른 버전으로 다시 만들 수 있다.
    assert cli.main(["build-kit", "--out", str(world["out"]), "--version", "0.2.0"]) == 0
    assert _count(world, "release") == 2


def test_build_kit_version_option_overrides_sf_toml(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: --version 이 sf.toml 의 version 보다 앞선다."""
    _approve_final(world)
    assert _build(world, "--version", "1.2.3", "--json") == 0
    assert _run_json(capsys)["data"]["version"] == "1.2.3"
    conn = open_store(world["db"])
    try:
        assert conn.execute("SELECT version FROM release").fetchone() == ("1.2.3",)
    finally:
        conn.close()


# ---------------------------------------------------------------- 라이선스 멈춤


def _stopped(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], code: int
) -> dict[str, Any]:
    """멈춤 공통 확인: 종료 코드, 묶음 없음, 판정표 보관, DB 에 release 등 없음."""
    assert _build(world, "--json") == code
    data = _run_json(capsys)
    assert data["exit_code"] == code
    assert not world["out"].exists()
    assert _count(world, "release") == 0 and _count(world, "build_kit") == 0
    assert _count(world, "sbom_component") == 0
    record = _sbom_record(world)
    assert record["components"]
    return record


def _by_name(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["name"]: c for c in record["components"]}


def test_build_kit_forbidden_wheel_stops_with_1(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-28, NFR-08: 금지 라이선스 wheel 이 있으면 종료 1."""
    world["downloader"].wheels["evil"] = ("1.0", ["License-Expression: AGPL-3.0-only"])
    _approve_final(world)
    record = _stopped(world, capsys, 1)
    assert _by_name(record)["evil"]["verdict"] == "forbidden"
    assert record["summary"]["forbidden"] == 1


def test_build_kit_forbidden_wins_over_unknown(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: 금지와 불명이 함께면 금지(1)가 앞선다."""
    world["downloader"].wheels["evil"] = ("1.0", ["License-Expression: GPL-3.0-only"])
    world["downloader"].wheels["vague"] = ("1.0", [])
    _approve_final(world)
    record = _stopped(world, capsys, 1)
    assert _by_name(record)["vague"]["verdict"] == "unknown"


def test_build_kit_unknown_license_stops_with_2(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-28: 라이선스를 알 수 없는 wheel 은 종료 2."""
    world["downloader"].wheels["vague"] = ("1.0", ["License: UNKNOWN"])
    _approve_final(world)
    record = _stopped(world, capsys, 2)
    assert _by_name(record)["vague"]["verdict"] == "unknown"


def test_build_kit_conditional_without_approval_stops_with_2(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-28: 승인 없는 조건부는 종료 2, 판정표에 approved_by 없음."""
    world["downloader"].wheels["mpl-lib"] = ("1.0", ["License-Expression: MPL-2.0"])
    _approve_final(world)
    record = _stopped(world, capsys, 2)
    comp = _by_name(record)["mpl-lib"]
    assert comp["verdict"] == "conditional" and comp["approved_by"] is None
    assert record["summary"]["conditional"] == 1 and record["summary"]["approved"] == 0


@pytest.mark.parametrize("by,on", [("", ""), ("이품질", ""), ("", "2027-02-09")])
def test_build_kit_half_filled_exception_is_not_approval(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str], by: str, on: str
) -> None:
    """T-26, BR-28: 예외가 있어도 approved_by·approved_on 둘 다 없으면 승인이 아니다."""
    world["downloader"].wheels["mpl-lib"] = ("1.0", ["License-Expression: MPL-2.0"])
    _edit(world, "license-allowlist.toml", ALLOWLIST + _exception("mpl-lib", "MPL-2.0", by, on))
    _approve_final(world)
    _stopped(world, capsys, 2)


def _exception(package: str, lic: str, by: str, on: str) -> str:
    return (f'\n[[exception]]\nname = "{package} 예외"\npackage = "{package}"\nlicense = "{lic}"\n'
            f'reason = "확인함"\napproved_by = "{by}"\napproved_on = "{on}"\n')  # fmt: skip


def test_build_kit_conditional_with_approval_passes(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-28: 승인된 예외가 있는 조건부는 통과, verdict 는 conditional 그대로, 승인자 기록."""
    world["downloader"].wheels["mpl-lib"] = ("1.0", ["License-Expression: MPL-2.0"])
    _edit(world, "license-allowlist.toml",
          ALLOWLIST + _exception("mpl-lib", "MPL-2.0", "이품질", "2027-02-09"))  # fmt: skip
    _approve_final(world)
    assert _build(world, "--json") == 0
    data = _run_json(capsys)
    comp = {c["name"]: c for c in data["data"]["components"]}["mpl-lib"]
    assert comp["verdict"] == "conditional" and comp["approved_by"] == "이품질"
    assert data["data"]["summary"]["conditional"] == 1 and data["data"]["summary"]["approved"] == 1
    conn = open_store(world["db"])
    try:
        row = conn.execute("SELECT verdict, license FROM sbom_component WHERE name = 'mpl-lib'"
                           ).fetchone()  # fmt: skip
    finally:
        conn.close()
    assert row == ("conditional", "MPL-2.0")
    assert world["out"].is_dir()


GPLV2 = "Classifier: License :: OSI Approved :: GNU General Public License v2 (GPLv2)"
BOOT = "GPL-2.0-or-later WITH Bootloader-exception"


def test_build_kit_pyinstaller_gplv2_classifier_only_needs_approval(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §3.1: 분류자가 GPLv2 뿐인 pyinstaller 는 예외가 없으면 멈춘다(종료 2).

    T-30(사람 결정): 납품물에 들어가지 않는 빌드 도구의 GPL 은 금지가 아니라 조건부다.
    """
    world["downloader"].wheels["pyinstaller"] = ("6.0.0", [GPLV2])
    _approve_final(world)
    record = _stopped(world, capsys, 2)
    comp = _by_name(record)["pyinstaller"]
    assert comp["verdict"] == "conditional" and comp["approved_by"] is None


def test_build_kit_exception_license_with_approval_passes(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §3.1: 예외 license(부트로더 예외)로 다시 판정, 승인 있으면 통과. 두 라이선스를
    남긴다."""
    world["downloader"].wheels["pyinstaller"] = ("6.0.0", [GPLV2])
    _edit(world, "license-allowlist.toml",
          ALLOWLIST + _exception("pyinstaller", BOOT, "이품질", "2027-02-09"))  # fmt: skip
    _approve_final(world)
    assert _build(world, "--json") == 0
    data = _run_json(capsys)
    comp = {c["name"]: c for c in data["data"]["components"]}["pyinstaller"]
    assert comp["verdict"] == "conditional" and comp["approved_by"] == "이품질"
    assert comp["license"] == BOOT and "GPLv2" in comp["metadata_license"]
    sbom = json.loads((world["out"] / "sbom.json").read_text(encoding="utf-8"))
    in_file = {c["name"]: c for c in sbom["components"]}["pyinstaller"]
    assert in_file["license"] == BOOT and "GPLv2" in in_file["metadata_license"]
    conn = open_store(world["db"])
    try:
        row = conn.execute("SELECT license, verdict FROM sbom_component WHERE name = 'pyinstaller'"
                           ).fetchone()  # fmt: skip
    finally:
        conn.close()
    assert row == (BOOT, "conditional")


def test_build_kit_exception_license_without_approval_stops_with_2(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §3.1: 예외 license 가 조건부인데 승인이 없으면 종료 2."""
    world["downloader"].wheels["pyinstaller"] = ("6.0.0", [GPLV2])
    _edit(world, "license-allowlist.toml", ALLOWLIST + _exception("pyinstaller", BOOT, "", ""))
    _approve_final(world)
    record = _stopped(world, capsys, 2)
    comp = _by_name(record)["pyinstaller"]
    assert comp["license"] == BOOT and comp["approved_by"] is None


def test_build_kit_exception_license_allowed_passes_without_approval(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §3.1: 예외 license 가 허용이면 승인 칸이 비어도 통과."""
    world["downloader"].wheels["pyinstaller"] = (
        "6.0.0",
        [GPLV2, "Classifier: License :: OSI Approved :: Apache Software License"],
    )
    _edit(
        world,
        "license-allowlist.toml",
        ALLOWLIST + _exception("pyinstaller", "GPL-2.0-or-later OR Apache-2.0", "", ""),
    )
    _approve_final(world)
    assert _build(world) == 0


def test_build_kit_exception_license_still_forbidden_stops_with_1(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §3.1: 예외 license 도 금지면 승인이 있어도 종료 1."""
    world["downloader"].wheels["pyinstaller"] = ("6.0.0", [GPLV2])
    _edit(
        world,
        "license-allowlist.toml",
        ALLOWLIST + _exception("pyinstaller", "AGPL-3.0-only", "이품질", "2027-02-09"),
    )
    _approve_final(world)
    _stopped(world, capsys, 1)


def test_build_kit_multiple_classifiers_are_strict(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §3.1: 분류자가 여럿이면 엄한 쪽(Apache 와 GPLv2 가 함께면 금지)."""
    world["downloader"].wheels["hooks"] = ("1.0", [
        "Classifier: License :: OSI Approved :: Apache Software License", GPLV2])  # fmt: skip
    _approve_final(world)
    record = _stopped(world, capsys, 1)
    assert _by_name(record)["hooks"]["verdict"] == "forbidden"


def test_build_kit_long_license_text_uses_classifier(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, 설계 §3.1: License 가 긴 전문이면 분류자로 판정한다."""
    world["downloader"].wheels["texty"] = (
        "1.0",
        ["License: " + "GPL 전문 " * 30, "Classifier: License :: OSI Approved :: MIT License"],
    )
    _approve_final(world)
    assert _build(world, "--json") == 0
    comp = {c["name"]: c for c in _run_json(capsys)["data"]["components"]}["texty"]
    assert comp["verdict"] == "allowed" and comp["license"] == "MIT License"


def test_build_kit_nonwheel_notice_with_forbidden_license_stops(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, BR-28: 화면 자원·글꼴도 판정한다."""
    notices = [
        *NOTICES,
        {"name": "badfont", "version": "1", "license": "AGPL-3.0-only", "text": "t"},
    ]
    _edit(world, "packaging/notices.json", json.dumps(notices))
    _approve_final(world)
    record = _stopped(world, capsys, 1)
    assert _by_name(record)["badfont"]["source"] == "static_asset"


def test_build_kit_stop_output_lists_problem_components(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26, §4: 멈추면 문제 구성(이름 버전 라이선스)을 나열하고 [실패] 로 보인다."""
    world["downloader"].wheels["evil"] = ("1.0", ["License-Expression: AGPL-3.0-only"])
    _approve_final(world)
    assert _build(world) == 1
    out = capsys.readouterr().out
    assert "evil" in out and "1.0" in out and "AGPL-3.0-only" in out
    assert "금지 1" in out
    assert out.splitlines()[-1].startswith("다음: ")


# ---------------------------------------------------------------- 캐시


def test_build_kit_uses_cached_python_installer(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: 캐시에 설치 파일이 있으면 받지 않고 그것을 쓴다."""
    cached = world["cache"] / "python" / "python-3.14.2-amd64.exe"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"MZ cached installer")
    _approve_final(world)
    assert _build(world) == 0
    assert world["fetcher"].calls == []
    assert (world["out"] / "python-3.14.2-amd64.exe").read_bytes() == b"MZ cached installer"


def test_build_kit_downloads_python_installer_once_into_cache(
    world: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """T-26: 없으면 받아 캐시에 두고, 다음 묶음에서는 받지 않는다."""
    _approve_final(world)
    assert _build(world) == 0
    cached = world["cache"] / "python" / "python-3.14.2-amd64.exe"
    assert world["fetcher"].calls == [("3.14.2", cached)]
    assert cached.is_file()
    assert (
        cli.main(["build-kit", "--out", str(world["out"].parent / "k2"), "--version", "0.2.0"]) == 0
    )
    assert len(world["fetcher"].calls) == 1


def test_build_kit_default_cache_dir_under_home(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """T-26: SF_CACHE_DIR 이 없으면 ~/.cache/specfactory."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.delenv("SF_CACHE_DIR")
    monkeypatch.setenv("HOME", str(home))
    _approve_final(world)
    assert _build(world) == 0
    expected = home / ".cache" / "specfactory"
    assert world["downloader"].calls[0]["cache"] == expected
    assert world["fetcher"].calls == [("3.14.2", expected / "python" / "python-3.14.2-amd64.exe")]


# ---------------------------------------------------------------- 출력


def test_build_kit_text_output(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    """T-26, §4: 머리, 대상 커밋, final 승인, Python, wheel 수, 라이선스 요약, 경로·해시, 다음
    할 일."""
    _approve_final(world)
    assert _build(world) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0].startswith(f"sf build-kit · {PKG} · RUN-")
    assert world["commit"][:12] in out and "이품질" in out
    assert "3.14.2" in out and "wheel 4" in out
    assert "허용 7 · 조건부 0(승인 0) · 불명 0 · 금지 0" in out
    kit = world["out"]
    assert str(kit) in out
    assert hashlib.sha256((kit / "SHA256SUMS").read_bytes()).hexdigest() in out
    assert (
        lines[-1].startswith("다음: ") and "build.ps1 -Kit" in lines[-1] and str(kit) in lines[-1]
    )


def test_build_kit_json_data(world: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    """T-26, §4: --json data 키와 다음 할 일."""
    data = _make_kit(world, capsys)
    body = data["data"]
    kit: Path = world["out"]
    assert data["command"] == "build-kit" and data["exit_code"] == 0
    assert body["commit"] == world["commit"] and body["version"] == "0.1.0"
    assert body["python"] == "3.14.2" and body["kit"] == str(kit) and body["wheels"] == 4
    assert body["sha256"] == hashlib.sha256((kit / "SHA256SUMS").read_bytes()).hexdigest()
    assert len(body["components"]) == 7
    assert {"name", "version", "license", "source", "use", "verdict", "approved_by"} <= set(
        body["components"][0]
    )
    assert body["summary"] == {"allowed": 7, "conditional": 0, "approved": 0, "unknown": 0,
                               "forbidden": 0}  # fmt: skip
    assert "build.ps1 -Kit" in data["next"] and str(kit) in data["next"]


# ---------------------------------------------------------------- 템플릿


def test_template_sf_toml_has_build_python_and_version() -> None:
    """T-26, 설계 §5: 템플릿 sf.toml 에 [build] python(3.15 계열 x.y.z)과 [project] version."""
    data = tomllib.loads((TEMPLATES / "sf.toml").read_text(encoding="utf-8"))
    assert data["build"]["python"] == "3.15.1"
    assert data["project"]["version"] == "0.1.0"


def test_template_requirements_build_pins_pyinstaller() -> None:
    """T-26, 설계 §5: packaging/requirements-build.txt 는 base.txt 를 잇고 PyInstaller 를
    고정한다."""
    text = (TEMPLATES / "packaging" / "requirements-build.txt").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert "-r ../backend/requirements/base.txt" in lines
    assert any(ln.lower().startswith("pyinstaller==") for ln in lines)
    assert all(ln.startswith("-r ") or "==" in ln for ln in lines)


def test_template_allowlist_example_documents_package_key() -> None:
    """T-26, 설계 §5: 허용 목록 [[exception]] 예시에 package 키, 파일은 여전히 유효한 TOML."""
    text = (TEMPLATES / "license-allowlist.toml").read_text(encoding="utf-8")
    tomllib.loads(text)
    comments = [ln for ln in text.splitlines() if ln.lstrip().startswith("#")]
    assert any("[[exception]]" in ln for ln in comments)
    assert any(ln.lstrip("# ").startswith("package") and "=" in ln for ln in comments)
