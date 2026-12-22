"""T-27 템플릿 packaging/ 테스트: build.ps1·launcher.py·app.spec 정적 검사, 찍은 프로젝트의 launcher
시험, PowerShell(pwsh) 시험.

관련: T-27, F-15, AC-15.1~15.5, AC-15.7, BR-18, BR-19, 7-cli-spec §5. 설계: sf-pilot/t27-design.md.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.

구현이 맞춰야 할 인터페이스
=======================

파일 (templates/project/)
    packaging/build.ps1     UTF-8 BOM 으로 시작한다 (시범과 같다. Windows PowerShell 5.1 이 한글을
                            읽으려면 필요). 자리표시 {{project}} 외에 업무 문구가 없다.
    packaging/launcher.py   main() -> int, install_net_guard() -> bool (apps/core/tests/unit/
                            test_launcher.py 머리 참고). 업무 이름은 APP_NAME 설정에서 읽는다.
    packaging/app.spec      PyInstaller 명세. notices.json 이 없으면 SystemExit.
    backend/apps/core/tests/unit/test_launcher.py   launcher 시험. 위치 결정: 업무 앱이 아니라
                            공통 틀(apps/core)에 기대므로 core 에 둔다. 찍으면 따라온다.

build.ps1 매개변수
    -Kit <폴더>   묶음 폴더. 생략하면 $PSScriptRoot 에 SHA256SUMS 가 있을 때 그 폴더, 없으면 저장소
    -Memo <글>    빌드 PC 메모 (build-result.json 의 memo)
    -Out <폴더>   작업·결과 폴더 (venv, python, package, *-SHA256SUMS.txt, build-result.json)
    -Only <단계>  시험용. 'Integrity' 면 무결성 단계만 하고 끝낸다 (통과 0, 멈춤 1). Out 에
                  가상환경·Python 설치 폴더를 만들지 않는다. 멈추면 그 단계까지의 결과로
                  <Out>/build-result.json 을 남긴다 (verdict "fail", failed_step 에 "무결성").
    단계 순서(출력의 `== <이름>` 줄): 무결성, Python, 오프라인 설치, 관문, 빌드,
    패키지 실행 시험, 결과
    무결성: SHA256SUMS 의 `<sha256>  <경로>` (옛 `<해시> *<경로>` 도) 전부 대조, 틀리거나 없는 파일,
            목록에 없는 파일(SHA256SUMS 와 -Out 이 묶음 안이면 그 폴더는 제외)이 있으면 종료 1.
    네트워크: 실행 시험의 환경에 APP_NET_GUARD=1, SF_NET_LOG=<Out>\\net-blocked.log.

pwsh 시험은 환경 변수 SF_PWSH(경로)나 PATH 의 pwsh 가 있을 때만 돈다. 실행할 때
POWERSHELL_TELEMETRY_OPTOUT=1 을 준다.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from sf.adapters.project_files import TemplateProjectFiles
from sf.release.domain import sha256sums_text

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "templates" / "project"
PACKAGING = TEMPLATE / "packaging"
BUILD_PS1 = PACKAGING / "build.ps1"
PROJECT = "edu-record"
BOM = b"\xef\xbb\xbf"
# 시범 업무에서 온 말. 템플릿에는 없어야 한다.
BUSINESS_WORDS = ["비품", "대여", "equipment", "loan", "loans", "Equipment"]

STEP_ORDER = ["무결성", "Python", "오프라인 설치", "관문", "빌드", "패키지 실행 시험", "결과"]


def _ps1() -> str:
    return BUILD_PS1.read_text(encoding="utf-8-sig")


# ---------------------------------------------------------------- 파일·자리표시


@pytest.mark.parametrize("name", ["build.ps1", "launcher.py", "app.spec"])
def test_template_packaging_files_exist(name: str) -> None:
    """T-27: 템플릿 packaging/ 에 build.ps1·launcher.py·app.spec 이 있다."""
    assert (PACKAGING / name).is_file()


def test_template_build_ps1_is_no_longer_the_placeholder() -> None:
    """T-27: 두 줄짜리 자리가 아니라 실제 스크립트다."""
    assert len(_ps1().splitlines()) > 60
    assert "T-27에서 구현한다" not in _ps1()


@pytest.mark.parametrize("name", ["build.ps1", "launcher.py", "app.spec"])
def test_template_packaging_has_no_business_words(name: str) -> None:
    """T-27: 자리표시({{project}}) 외 업무 문구가 없다."""
    text = (PACKAGING / name).read_text(encoding="utf-8-sig")
    found = [w for w in BUSINESS_WORDS if w in text]
    assert not found, f"{name}: {found}"


def test_template_build_ps1_starts_with_utf8_bom_like_the_pilot() -> None:
    """T-27: 시범 build.ps1 처럼 UTF-8 BOM 으로 시작한다 (한글, Windows PowerShell 5.1)."""
    assert BUILD_PS1.read_bytes().startswith(BOM)
    assert not (PACKAGING / "launcher.py").read_bytes().startswith(BOM)


def test_template_launcher_reads_app_name_from_settings() -> None:
    """T-27: 업무 문구 대신 APP_NAME 설정에서 이름을 읽는다."""
    assert "APP_NAME" in (PACKAGING / "launcher.py").read_text(encoding="utf-8")


def test_template_app_spec_stops_without_notices() -> None:
    """T-27, A11-01: notices.json 이 없으면 멈춘다 (조용히 건너뛰지 않는다)."""
    spec = (PACKAGING / "app.spec").read_text(encoding="utf-8")
    assert "notices.json" in spec
    assert "raise SystemExit" in spec
    assert "if notices.exists():" not in spec


# ---------------------------------------------------------------- build.ps1 정적 검사


def test_build_ps1_parameters() -> None:
    """T-27, 7-cli-spec §5: -Kit, -Memo, -Out 매개변수가 있다 (시험용 -Only 포함)."""
    text = _ps1()
    param = text[text.index("param(") : text.index(")", text.index("param("))]
    for name in ("Kit", "Memo", "Out", "Only"):
        assert re.search(rf"\$\s*{name}\b", param), name


def test_build_ps1_steps_in_order() -> None:
    """T-27, AC-15.1~15.3: 무결성, Python, 오프라인 설치, 관문, 빌드, 실행 시험, 결과 순서."""
    text = _ps1()
    positions = []
    for name in STEP_ORDER:
        found = re.search(rf'Step\s+"[^"]*{re.escape(name)}', text)
        assert found, f"단계 {name} 없음"
        positions.append(found.start())
    assert positions == sorted(positions), dict(zip(STEP_ORDER, positions, strict=True))


def test_build_ps1_offline_install_with_hashes() -> None:
    """T-27, BR-18, AC-15.1: 묶음 방식은 --no-index --require-hashes 와 requirements.lock.txt."""
    text = _ps1()
    for needle in ("--no-index", "--require-hashes", "requirements.lock.txt", "--find-links"):
        assert needle in text, needle
    assert text.index("--require-hashes") > text.index("무결성")


def test_build_ps1_integrity_is_checked_before_install() -> None:
    """T-27, BR-18: SHA256SUMS 대조(Get-FileHash)가 설치(pip install)보다 앞선다."""
    text = _ps1()
    assert text.index("SHA256SUMS") < text.index("pip")
    assert text.index("Get-FileHash") < text.index("pip")


def test_build_ps1_python_installer_flags() -> None:
    """T-27, 설계 §2: 묶음의 Python 을 사용자 범위·조용히 설치한다."""
    text = _ps1()
    for needle in ("/quiet", "InstallAllUsers=0", "Include_launcher=0", "PrependPath=0"):
        assert needle in text, needle
    assert "python-" in text and "-amd64.exe" in text


def test_build_ps1_gate_checks_and_skips() -> None:
    """T-27, 설계 §2.4: 관문 재실행에 쓰이는 검사 번호와 pip-audit 생략 표시."""
    text = _ps1()
    for needle in ("검사 1", "검사 2", "검사 3", "검사 4", "검사 6", "검사 7", "검사 14"):
        assert needle in text, needle
    assert "생략" in text and "pip-audit" in text


def test_build_ps1_package_smoke_runs_with_net_guard() -> None:
    """T-27, AC-15.2~15.3: 실행 시험은 APP_NET_GUARD·SF_NET_LOG 를 주고 E2E_PACKAGE 로 돈다."""
    text = _ps1()
    for needle in ("APP_NET_GUARD", "SF_NET_LOG", "net-blocked.log", "E2E_PACKAGE", "SC-01"):
        assert needle in text, needle
    assert "e2e" in text


def test_build_ps1_writes_build_result_json_fields() -> None:
    """T-27, 7-cli-spec §5: build-result.json 과 package-SHA256SUMS.txt, 필드 이름 전부."""
    text = _ps1()
    assert "build-result.json" in text and "package-SHA256SUMS.txt" in text
    for key in (
        "sf.build-result.v1",
        "kit_sha256",
        "commit",
        "built_at",
        "python",
        "pyinstaller",
        "package_sha256",
        "checks",
        "network",
        "memo",
        "verdict",
        "failed_step",
    ):
        assert key in text, key
    assert text.rindex("build-result.json") > text.index("결과")


def test_build_ps1_repo_mode_leaves_kit_sha256_null() -> None:
    """T-27, 설계 §2: 저장소 방식(SHA256SUMS 없음)은 무결성 '없음', kit_sha256 null."""
    text = _ps1()
    assert "없음" in text and "$null" in text


def test_build_ps1_stops_without_notices() -> None:
    """T-27, A11-01: notices.json 이 없으면 빌드 전에 멈춘다."""
    text = _ps1()
    assert "notices.json" in text


# ---------------------------------------------------------------- 찍은 프로젝트의 launcher 시험


def test_stamped_project_has_launcher_tests_that_pass(tmp_path: Path) -> None:
    """T-27: 템플릿을 찍으면 launcher 시험이 따라오고 그 프로젝트 pytest 에서 통과한다.

    waitress 가 없는 환경에서는 서버를 여는 시험만 건너뛴다 (실패는 없어야 한다).
    """
    target = tmp_path / PROJECT
    TemplateProjectFiles(TEMPLATE).create(target, PROJECT)
    test_file = target / "backend" / "apps" / "core" / "tests" / "unit" / "test_launcher.py"
    assert test_file.is_file()
    assert "{{project}}" not in test_file.read_text(encoding="utf-8")
    assert (target / "packaging" / "launcher.py").is_file()
    env = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    backend = target / "backend"
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test_file)],
        cwd=backend,  # 이 폴더의 pyproject.toml 이 DJANGO_SETTINGS_MODULE 을 정한다
        env=env,
        capture_output=True,
        text=True,
        timeout=540,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-1000:]
    assert "passed" in done.stdout


# ---------------------------------------------------------------- pwsh 시험


def _pwsh() -> str | None:
    configured = os.environ.get("SF_PWSH")
    if configured and Path(configured).is_file():
        return configured
    return shutil.which("pwsh")


PWSH = _pwsh()
needs_pwsh = pytest.mark.skipif(PWSH is None, reason="pwsh(SF_PWSH 또는 PATH)가 없다")


def _ps(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    assert PWSH is not None
    env = {**os.environ, "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


@needs_pwsh
def test_build_ps1_parser_reports_no_syntax_errors() -> None:
    """T-27, 설계 §6: PowerShell 파서가 build.ps1 에서 문법 오류를 0개 찾는다."""
    command = (
        "$e = $null; $t = $null; "
        "[System.Management.Automation.Language.Parser]::ParseFile("
        f"'{BUILD_PS1}', [ref]$t, [ref]$e) | Out-Null; "
        "if ($e) { $e | ForEach-Object { Write-Output $_.Message }; exit 1 }; Write-Output 'OK'"
    )
    done = _ps(["-Command", command])
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip().endswith("OK")


def _make_kit(base: Path) -> Path:
    """맞는 가짜 묶음: 목록의 해시가 모두 실제 파일과 같다. 값은 지어낸 것이다."""
    kit = base / "kit"
    files = {
        "src/backend/manage.py": b"# fake backend\n",
        "src/sf.toml": b"[project]\nname = 'edu-record'\n",
        "wheelhouse/Django-5.2.1-py3-none-any.whl": b"PK fake wheel",
        "requirements.lock.txt": b"Django==5.2.1 --hash=sha256:00\n",
        "python-3.14.2-amd64.exe": b"MZ fake installer",
        "sbom.json": b'{"commit": "abc"}\n',
        "build.ps1": b"# placeholder\n",
    }
    for rel, data in files.items():
        path = kit / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    hashes = {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}
    (kit / "SHA256SUMS").write_text(sha256sums_text(hashes), encoding="utf-8")
    return kit


def _integrity(kit: Path, out: Path) -> subprocess.CompletedProcess[str]:
    return _ps(["-File", str(BUILD_PS1), "-Kit", str(kit), "-Out", str(out), "-Only", "Integrity"])


def _nothing_installed(out: Path) -> None:
    """설치 단계에 가지 않았다: Out 에 가상환경·Python 설치 폴더·패키지가 없다."""
    if not out.exists():
        return
    names = {p.name.lower() for p in out.rglob("*")}
    assert not names & {"venv", ".venv", "python", "scripts", "package", "pyinstaller"}


@needs_pwsh
def test_build_ps1_integrity_passes_for_matching_kit(tmp_path: Path) -> None:
    """T-27, BR-18: 목록과 모두 맞는 묶음은 무결성만 통과해 종료 0, 설치 안 함."""
    kit = _make_kit(tmp_path)
    out = tmp_path / "out"
    done = _integrity(kit, out)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "무결성" in done.stdout
    _nothing_installed(out)


@needs_pwsh
def test_build_ps1_integrity_stops_on_changed_byte(tmp_path: Path) -> None:
    """T-27, BR-18, AC-15.1: 한 바이트 바뀐 묶음은 종료 1, 파일 표시, 설치 안 함, 결과 fail."""
    kit = _make_kit(tmp_path)
    target = kit / "src" / "backend" / "manage.py"
    target.write_bytes(b"# fake backend!\n")
    out = tmp_path / "out"
    done = _integrity(kit, out)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "src/backend/manage.py" in done.stdout + done.stderr
    _nothing_installed(out)
    result = json.loads((out / "build-result.json").read_text(encoding="utf-8-sig"))
    assert result["schema"] == "sf.build-result.v1"
    assert result["verdict"] == "fail" and "무결성" in result["failed_step"]


@needs_pwsh
def test_build_ps1_integrity_stops_on_unlisted_file(tmp_path: Path) -> None:
    """T-27, BR-18: 목록에 없는 파일이 묶음에 있으면 종료 1."""
    kit = _make_kit(tmp_path)
    (kit / "wheelhouse" / "evil-1.0-py3-none-any.whl").write_bytes(b"PK extra")
    out = tmp_path / "out"
    done = _integrity(kit, out)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "evil-1.0-py3-none-any.whl" in done.stdout + done.stderr
    _nothing_installed(out)


@needs_pwsh
def test_build_ps1_integrity_stops_on_missing_file(tmp_path: Path) -> None:
    """T-27, BR-18: 목록에 있는데 없는 파일이면 종료 1."""
    kit = _make_kit(tmp_path)
    (kit / "sbom.json").unlink()
    out = tmp_path / "out"
    done = _integrity(kit, out)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "sbom.json" in done.stdout + done.stderr
    _nothing_installed(out)


@needs_pwsh
def test_build_ps1_integrity_reads_old_pilot_format(tmp_path: Path) -> None:
    """T-27: 시범 옛 형식 `<해시> *<경로>` 의 SHA256SUMS 도 읽는다 (맞으면 0, 틀리면 1)."""
    kit = _make_kit(tmp_path)
    sums = kit / "SHA256SUMS"
    old = re.sub(r"^([0-9a-f]{64})  (.+)$", r"\1 *\2", sums.read_text(encoding="utf-8"), flags=re.M)
    assert " *" in old
    sums.write_text(old, encoding="utf-8")
    assert _integrity(kit, tmp_path / "out1").returncode == 0
    (kit / "sbom.json").write_bytes(b'{"commit": "xyz"}\n')
    assert _integrity(kit, tmp_path / "out2").returncode == 1
