"""T-28 템플릿 packaging/build.ps1 반입 묶음 단계 테스트: 정적 검사, 찍은 프로젝트의 release_info
시험, PowerShell(pwsh) 시험.

관련: T-28, F-17, AC-17.1~17.4, BR-18, BR-19, 7-cli-spec §5. 설계: sf-pilot/t28-design.md §3·§4.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.

구현이 맞춰야 할 것
===================

build.ps1
    단계 8개 ($Total 8): 기존 7개 뒤에 `Step "반입 묶음"` 이 마지막이다. 실패하면 failed_step 은
    "반입 묶음".
    build-result.json 은 schema "sf.build-result.v2" 이고 필드 bundle(`<project>-<version>-win64`
    또는 null)과 bundle_sha256(묶음 SHA256SUMS.txt 해시 또는 null)을 더한다.
    묶음 안 <project>\\_internal\\packaging\\release.json 은 schema "sf.release-info.v1",
    SHA256SUMS.txt 목록에서 빠지는 유일한 파일(자신과 함께)이다.
    저장소 방식은 이 단계를 `[주의] 없음 (저장소 방식: 반입 묶음을 만들지 않음)` 으로 넘긴다.
    시험용 진입점은 더하지 않는다 (-Only 는 Integrity 만). 8단계 실행은 Windows 에서 사람이 본다.
backend/config/settings/base.py  release_info(path) -> dict[str, str]
    (시험은 templates/project/backend/apps/core/tests/unit/test_release_info.py, 찍은 프로젝트에서
    돈다. 여기서는 그 시험이 찍은 프로젝트에서 통과하는지 본다.)

pwsh 시험은 환경 변수 SF_PWSH(경로), 없으면 sf-pilot/tools/pwsh/pwsh, 없으면 PATH 의 pwsh 가
있을 때만 돈다. 실행할 때 POWERSHELL_TELEMETRY_OPTOUT=1 을 준다.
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
from typing import Any

import pytest

from sf.adapters.project_files import TemplateProjectFiles

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "templates" / "project"
PACKAGING = TEMPLATE / "packaging"
BUILD_PS1 = PACKAGING / "build.ps1"
README = PACKAGING / "docs" / "README.txt"
PROJECT = "edu-record"
LOCAL_PWSH = Path("/Users/kevin/Documents/work/sf-pilot/tools/pwsh/pwsh")

STEPS = [
    "무결성",
    "Python",
    "오프라인 설치",
    "관문",
    "빌드",
    "패키지 실행 시험",
    "결과",
    "반입 묶음",
]
# 설계 메모 §4 의 해시 확인 한 줄 (묶음 폴더에서 실행한다).
HASH_ONE_LINER = (
    "Get-Content .\\SHA256SUMS.txt -Encoding UTF8 | ForEach-Object { $h, $p = $_ -split '  ', 2; "
    "if ((Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash -ne $h.ToUpper()) "
    '{ "다름: $p" } }'
)


def _ps1() -> str:
    return BUILD_PS1.read_text(encoding="utf-8-sig")


# ---------------------------------------------------------------- build.ps1 정적 검사


def test_build_ps1_has_eight_steps() -> None:
    """T-28, 설계 §3: 단계는 8개 ($Total 8)이고 [n/8] 로 보인다."""
    assert re.search(r"\$(?:script:)?Total\s*=\s*8\b", _ps1())
    assert not re.search(r"\$(?:script:)?Total\s*=\s*7\b", _ps1())


def test_build_ps1_bundle_step_is_last_of_eight_in_order() -> None:
    """T-28, AC-17.1: 단계 이름이 순서대로 8개이고 `반입 묶음` 이 마지막이다."""
    text = _ps1()
    calls = re.findall(r'^\s*Step\s+"([^"]+)"', text, flags=re.M)
    assert calls == STEPS


def test_build_ps1_failed_step_can_be_bundle_step() -> None:
    """T-28: 단계 이름이 failed_step 으로 그대로 적히므로 `반입 묶음` 이 이름이다."""
    assert 'Step "반입 묶음"' in _ps1()
    assert "failed_step" in _ps1()


def test_build_ps1_build_result_is_v2_with_bundle_fields() -> None:
    """T-28, 설계 §3: schema v2, bundle·bundle_sha256 필드. v1 문자열은 남지 않는다."""
    text = _ps1()
    assert "sf.build-result.v2" in text and "sf.build-result.v1" not in text
    for key in ("bundle", "bundle_sha256"):
        assert re.search(rf"\b{key}\b", text), key
    assert "-win64" in text


def test_build_ps1_writes_release_json_and_sums_without_it() -> None:
    """T-28, 사용자 결정 1: release.json(sf.release-info.v1)을 쓰고 SHA256SUMS.txt 에서 뺀다."""
    text = _ps1()
    assert "release.json" in text and "sf.release-info.v1" in text
    assert "SHA256SUMS.txt" in text and "EVIDENCE-SUMMARY.txt" in text
    for field in ("kit_sha256", "bundle_sha256", "built_at", "commit", "project", "version"):
        assert field in text, field
    assert "_internal" in text
    # 목록을 만드는 쪽이 release.json 을 제외한다.
    assert re.search(r"release\.json", text[text.index("SHA256SUMS.txt") :])


def test_build_ps1_bundle_folder_is_under_out_bundle() -> None:
    """T-28, 설계 §3: <Out>\\bundle\\<project>-<version>-win64 를 만든다."""
    text = _ps1()
    assert re.search(r"[\"']bundle[\"']|\\bundle\\", text)
    assert "THIRD_PARTY_NOTICES.txt" in text and "README.txt" in text and "licenses" in text


def test_build_ps1_repo_mode_skips_bundle_with_warning() -> None:
    """T-28, 설계 §3: 저장소 방식은 `주의` 로 넘기고 반입 묶음을 만들지 않는다."""
    text = _ps1()
    assert "저장소 방식: 반입 묶음을 만들지 않음" in text
    assert "주의" in text


def test_build_ps1_final_output_mentions_bundle_and_usb() -> None:
    """T-28, 설계 §3: 끝 출력에 `반입 묶음:` 줄과 내부망으로 옮기라는 안내."""
    text = _ps1()
    assert "반입 묶음:" in text and "SHA256SUMS.txt 해시" in text
    assert "sf evidence --import" in text
    assert "반입 묶음 폴더를 내부망으로 옮긴다" in text


def test_build_ps1_keeps_utf8_bom_and_integrity_only_option() -> None:
    """T-28: BOM 과 -Only Integrity 는 그대로, 새 시험용 -Only 값은 더하지 않는다."""
    assert BUILD_PS1.read_bytes().startswith(b"\xef\xbb\xbf")
    text = _ps1()
    assert "Integrity" in text
    param = text[text.index("param(") : text.index(")", text.index("param("))]
    for name in ("Kit", "Memo", "Out", "Only"):
        assert re.search(rf"\$\s*{name}\b", param), name


# ---------------------------------------------------------------- 찍은 프로젝트의 release_info 시험


def test_stamped_project_has_release_info_tests_that_pass(tmp_path: Path) -> None:
    """T-28: 템플릿을 찍으면 release_info 시험과 설명서 틀이 따라오고 그 프로젝트 pytest 에서
    통과한다."""
    target = tmp_path / PROJECT
    TemplateProjectFiles(TEMPLATE).create(target, PROJECT)
    test_file = target / "backend" / "apps" / "core" / "tests" / "unit" / "test_release_info.py"
    assert test_file.is_file()
    assert "{{project}}" not in test_file.read_text(encoding="utf-8")
    readme = target / "packaging" / "docs" / "README.txt"
    assert readme.is_file() and "{{project}}" not in readme.read_text(encoding="utf-8-sig")
    env = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test_file)],
        cwd=target / "backend",  # 이 폴더의 pyproject.toml 이 DJANGO_SETTINGS_MODULE 을 정한다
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
    if LOCAL_PWSH.is_file():
        return str(LOCAL_PWSH)
    return shutil.which("pwsh")


PWSH = _pwsh()
needs_pwsh = pytest.mark.skipif(PWSH is None, reason="pwsh(SF_PWSH, 시범 tools/pwsh, PATH)가 없다")


def _ps(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    assert PWSH is not None
    env = {**os.environ, "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", *args],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@needs_pwsh
def test_build_ps1_parser_reports_no_syntax_errors_with_bundle_step() -> None:
    """T-28: 반입 묶음 단계가 들어간 build.ps1 도 PowerShell 파서 오류가 0개다."""
    command = (
        "$e = $null; $t = $null; "
        "[System.Management.Automation.Language.Parser]::ParseFile("
        f"'{BUILD_PS1}', [ref]$t, [ref]$e) | Out-Null; "
        "if ($e) { $e | ForEach-Object { Write-Output $_.Message }; exit 1 }; Write-Output 'OK'"
    )
    done = _ps(["-Command", command])
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip().endswith("OK")


def _bundle(base: Path) -> Path:
    """맞는 가짜 반입 묶음: SHA256SUMS.txt 가 모든 파일(자신과 release.json 제외)을 적는다."""
    bundle = base / "edu-record-0.1.0-win64"
    files = {
        "README.txt": "설치 설명서\n".encode(),
        "THIRD_PARTY_NOTICES.txt": b"notices\n",
        "licenses/Django-5.2.1.txt": b"license text\n",
        "EVIDENCE-SUMMARY.txt": "증거 요약\n".encode(),
        "edu-record/edu-record.exe": b"MZ fake exe",
        "edu-record/_internal/base_library.zip": b"PK fake",
        "edu-record/_internal/packaging/notices.json": b"[]",
    }
    for rel, data in files.items():
        path = bundle / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    rows = sorted((rel, hashlib.sha256(data).hexdigest()) for rel, data in files.items())
    text = "".join(f"{digest}  {rel}\n" for rel, digest in rows)
    (bundle / "SHA256SUMS.txt").write_text(text, encoding="utf-8-sig")
    # release.json 은 목록에서 빠진다: 해시가 자기 자신을 품을 수 없기 때문이다.
    (bundle / "edu-record/_internal/packaging/release.json").write_text(
        '{"schema": "sf.release-info.v1"}', encoding="utf-8"
    )
    return bundle


def _verify(bundle: Path) -> str:
    done = _ps(["-Command", HASH_ONE_LINER], cwd=bundle)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@needs_pwsh
def test_hash_one_liner_prints_nothing_for_intact_bundle(tmp_path: Path) -> None:
    """T-28, AC-17.4, 설계 §4: 맞는 묶음 폴더에서는 아무것도 출력하지 않는다
    (release.json 은 목록에 없으므로 시험하지 않는다)."""
    assert _verify(_bundle(tmp_path)).strip() == ""


@needs_pwsh
def test_hash_one_liner_reports_changed_file(tmp_path: Path) -> None:
    """T-28, AC-17.4: 한 바이트 바뀐 파일은 `다름: <경로>` 로 나온다."""
    bundle = _bundle(tmp_path)
    (bundle / "edu-record" / "edu-record.exe").write_bytes(b"MZ fake exe!")
    out = _verify(bundle)
    assert out.strip().splitlines() == ["다름: edu-record/edu-record.exe"]


@needs_pwsh
def test_hash_one_liner_ignores_release_json_changes(tmp_path: Path) -> None:
    """T-28, 사용자 결정 1: release.json 은 목록 밖이라 내용이 달라도 `다름` 이 나오지 않는다."""
    bundle = _bundle(tmp_path)
    (bundle / "edu-record/_internal/packaging/release.json").write_text("{}", encoding="utf-8")
    assert _verify(bundle).strip() == ""


@needs_pwsh
def test_hash_one_liner_reports_every_changed_file(tmp_path: Path) -> None:
    """T-28: 바뀐 파일이 둘이면 둘 다 나온다 (첫 오류에서 멈추지 않는다)."""
    bundle = _bundle(tmp_path)
    (bundle / "README.txt").write_bytes(b"changed")
    (bundle / "licenses" / "Django-5.2.1.txt").write_bytes(b"changed")
    lines = _verify(bundle).strip().splitlines()
    assert sorted(lines) == ["다름: README.txt", "다름: licenses/Django-5.2.1.txt"]


def test_hash_one_liner_is_the_one_in_the_readme() -> None:
    """T-28, 설계 §4: 설명서에 적는 한 줄이 시험한 줄과 같다."""
    lines = [ln.strip() for ln in README.read_text(encoding="utf-8-sig").splitlines()]
    assert HASH_ONE_LINER in lines


# ---------------------------------------------------------------- 8단계 실행 (함수만 떼어)

_RUN_BUNDLE = r"""
$ErrorActionPreference = "Stop"
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:T_PS1, [ref]$null, [ref]$null)
$kind = [System.Management.Automation.Language.FunctionDefinitionAst]
$found = $ast.FindAll({ $args[0] -is $kind }, $true)
foreach ($f in $found) { . ([scriptblock]::Create($f.Extent.Text)) }
$Project = "edu-record"; $Version = "0.1.0"; $Commit = "c" * 40; $KitSha = "a" * 64
$Memo = "빌드 PC 1호기"; $KitMode = $true; $KitDir = $env:T_KIT; $OutDir = $env:T_OUT
$Utf8 = New-Object System.Text.UTF8Encoding $false
$Utf8Bom = New-Object System.Text.UTF8Encoding $true
$script:Checks = New-Object System.Collections.Generic.List[object]
Add-Check 17 "패키지 실행 시험" "pass" "SC-01 E2E 6 passed"
Add-Check 8 "pip-audit" "skipped" "생략: 인터넷 필요"
$script:Network = [ordered]@{ verdict = "pass"; blocked = 0 }
$script:PythonVersion = "3.14.2"; $script:PyInstallerVersion = "6.16.0"
$script:PackageSha = "e" * 64
$script:BuiltAt = $null; $script:Bundle = $null; $script:BundleSha = $null
$script:FailedStep = $null
$verdict = "pass"
try { Invoke-Bundle } catch { $verdict = "fail"; Write-Output $_.Exception.Message }
Write-Result $verdict
"""


def _run_bundle(tmp_path: Path, internal: bool = True) -> tuple[Path, dict[str, Any], str]:
    """가짜 빌드 묶음(release/)과 패키지로 build.ps1 의 8단계 함수만 돌린다."""
    kit, out = tmp_path / "kit", tmp_path / "out"
    gate = {"gate": "backend", "run": "RUN-1", "commit": "b" * 40,
            "finished_at": "2027-02-10T13:00:00+00:00",
            "checks": [{"no": 1, "name": "테스트", "verdict": "pass"}]}  # fmt: skip
    summary = {
        "schema": "sf.kit-summary.v1",
        "approvals": [{"stage": "final", "approver": "이품질", "commit": "c" * 40,
                       "decided_at": "2027-02-10T13:00:00+00:00"}],
        "gates": [gate],
        "licenses": {
            "summary": {"allowed": 7, "conditional": 1, "approved": 1, "unknown": 0,
                        "forbidden": 0},
            "exceptions": [{"name": "mpl-lib", "license": "MPL-2.0", "approved_by": "이품질",
                            "approved_on": "2027-02-09"}],
        },
    }  # fmt: skip
    files = {
        kit / "release/README.txt": "설명서\n",
        kit / "release/THIRD_PARTY_NOTICES.txt": "고지\n",
        kit / "release/licenses/Django-5.2.1.txt": "전문\n",
        kit / "release/evidence-summary.json": json.dumps(summary, ensure_ascii=False),
        out / "package/edu-record/edu-record.exe": "MZ",
    }
    if internal:
        files[out / "package/edu-record/_internal/packaging/notices.json"] = "[]"
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    script = tmp_path / "run.ps1"
    script.write_text(_RUN_BUNDLE, encoding="utf-8-sig")
    with pytest.MonkeyPatch.context() as patch:
        for name, value in (("T_PS1", BUILD_PS1), ("T_KIT", kit), ("T_OUT", out)):
            patch.setenv(name, str(value))
        done = _ps(["-File", str(script)])
    assert done.returncode == 0, done.stdout + done.stderr
    result = json.loads((out / "build-result.json").read_text(encoding="utf-8"))
    return out / "bundle" / "edu-record-0.1.0-win64", result, done.stdout


@needs_pwsh
def test_bundle_step_writes_consistent_bundle(tmp_path: Path) -> None:
    """T-28, AC-17.1·17.3·17.4: 묶음 구성, 해시 목록에서 빠지는 두 파일, 네 곳의 같은 묶음 해시."""
    bundle, result, _ = _run_bundle(tmp_path)
    sums = bundle / "SHA256SUMS.txt"
    listed = {line.split("  ", 1)[1] for line in sums.read_text("utf-8-sig").splitlines()}
    present = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file()}
    info_path = "edu-record/_internal/packaging/release.json"
    assert present - listed == {"SHA256SUMS.txt", info_path}
    assert listed == {"README.txt", "THIRD_PARTY_NOTICES.txt", "licenses/Django-5.2.1.txt",
                      "EVIDENCE-SUMMARY.txt", "edu-record/edu-record.exe",
                      "edu-record/_internal/packaging/notices.json"}  # fmt: skip
    info = json.loads((bundle / info_path).read_text(encoding="utf-8"))
    digest = hashlib.sha256(sums.read_bytes()).hexdigest()
    assert info["schema"] == "sf.release-info.v1" and info["kit_sha256"] == "a" * 64
    assert info["bundle_sha256"] == result["bundle_sha256"] == digest
    assert result["bundle"] == bundle.name and result["verdict"] == "pass"
    assert info["built_at"] == result["built_at"]
    assert _verify(bundle).strip() == ""


@needs_pwsh
def test_bundle_step_evidence_summary_joins_mac_and_windows(tmp_path: Path) -> None:
    """T-28, AC-17.3, 사용자 결정 2: 맥의 승인·관문·라이선스와 Windows 검사가 한 장에 있다."""
    bundle, _, _ = _run_bundle(tmp_path)
    raw = (bundle / "EVIDENCE-SUMMARY.txt").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    for needle in ("빌드 PC 1호기", "final 승인  이품질", "backend 관문 통과  RUN-1",
                   "검사 1 테스트  [통과]", "예외 mpl-lib  MPL-2.0",
                   "검사 17 패키지 실행 시험  [통과]",
                   "검사 8 pip-audit  [생략]", "막은 외부 연결 0건", "PyInstaller 6.16.0", "e" * 64,
                   "sf evidence"):  # fmt: skip
        assert needle in text, needle


@needs_pwsh
def test_bundle_step_failure_leaves_no_half_made_bundle(tmp_path: Path) -> None:
    """T-28: _internal 이 없으면 멈추고, 덜 된 폴더를 지우며 bundle 필드는 둘 다 null 이다."""
    bundle, result, output = _run_bundle(tmp_path, internal=False)
    assert "_internal" in output
    assert not bundle.exists()
    assert result["bundle"] is None and result["bundle_sha256"] is None
