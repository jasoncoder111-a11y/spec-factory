"""T-26 빌드 묶음의 순수 규칙 테스트: 라이선스 판정, METADATA, 예외 승인, 종료 코드, 해시 목록,
요구 파일 읽기, PEP 508 표지 평가, 간접 의존성 검사, 다운로더 어댑터.

관련: T-26, F-15, AC-15.6, BR-17, BR-18, BR-28, NFR-08, A-05. 설계: sf-pilot/t26-design.md.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.

구현이 맞춰야 할 인터페이스
===========================

`sf/gate/scans.py`
    classify_license(name) -> "allowed"|"conditional"|"unknown"|"forbidden"
        기존 이름 문자열을 그대로 다루고 SPDX 식을 더한다. 대문자 OR/AND/WITH 단어와 괄호만 연산자로
        본다(식별자 안의 소문자 or 는 연산자가 아니다: "GPL-2.0-or-later").
        A OR B = 너그러운 쪽, A AND B = 엄한 쪽 (allowed < conditional < unknown < forbidden),
        "<GPL 계열> WITH <예외>" = conditional, 그 밖의 WITH 는 앞 식별자의 판정.

`sf/release/domain.py` (순수)
    Component(name, version, license, source, use, verdict, approved_by=None, metadata_license=None)
        frozen dataclass. license = 판정에 쓴 라이선스(DB license 칸), metadata_license = wheel
        메타데이터가 말한 라이선스(예외로 바뀐 경우 sbom.json 에 함께 남김, 아니면 None)
        source: wheel|static_asset|font|generated_code, use: runtime|build|gate,
        verdict: allowed|conditional|unknown|forbidden, approved_by: 승인자 또는 None
    license_from_metadata(text) -> str
        헤더(첫 빈 줄 앞)만 본다. License-Expression, 없으면 License(빈 값·UNKNOWN 은 없는 것,
        한 줄 80자 넘거나 여러 줄인 전문도 없는 것),
        없으면 `Classifier: License :: ... :: <끝 조각>` 들을 " AND " 로 이은 것. 없으면 "".
    exception_approver(package, exceptions) -> str | None
        exceptions = license-allowlist.toml 의 [[exception]] 표 목록(dict). `package` 가
        같고(이름 정규화)
        approved_by·approved_on 이 둘 다 공백 아닌 첫 예외의 approved_by. 없으면 None.
    judge_wheel(name, version, metadata_license, use, exceptions) -> Component   (source="wheel")
        예외가 판정을 대신한다(설계 §3.1): exceptions 중 package 가 같은(정규화) 첫 예외가 있으면 그
        예외의 `license` 로 다시 판정한다(license=예외 license, metadata_license=원래 값).
        결과가 forbidden 이면 금지 그대로, conditional 이면 approved_by 가 승인자(두 칸 채움)
        아니면 None,
        allowed 면 통과. 예외가 없으면 metadata_license 로 판정하고 conditional 은 승인 없음.
        approved_by 는 conditional 일 때만 채운다.
    kit_exit_code(components) -> int
        금지 있으면 1 > 불명 있으면 2 > 승인 없는(approved_by None) 조건부 있으면 2 > 0.
    sha256sums_text(hashes: Mapping[str, str]) -> str
        `<sha256>  <경로>` 한 줄씩 줄바꿈으로 끝맺음. 경로 정렬, 역슬래시는 슬래시로,
        "SHA256SUMS" 제외.
    lock_text(wheels: Sequence[tuple[str, str, str]]) -> str
        (이름, 버전, sha256) -> `이름==버전 --hash=sha256:<해시>` 한 줄씩, 이름(소문자) 순,
        줄바꿈으로 끝맺음.
    normalize_name(name) -> str            소문자, `_`·`.` 는 `-`
    python_installer_name(version) -> str  "python-<v>-amd64.exe"
    python_installer_url(version) -> str
    "https://www.python.org/ftp/python/<v>/python-<v>-amd64.exe"
    missing_dependencies(requires_dist: Iterable[str], present: Collection[str], python: str) ->
    list[str]
        Requires-Dist 줄들을 Windows 대상(extra "")으로 평가해 필요한데 present(정규화된 이름)에
        없는 이름을 정규화해 정렬하여 돌려준다. 버전 범위·extras 대괄호는 이름만 본다.

`sf/release/markers.py` (순수)
    evaluate_marker(marker: str, python: str, extra: str = "") -> bool     python = "x.y.z"
        PEP 508 표지. 대상 환경: sys_platform win32, platform_system Windows, os_name nt,
        platform_machine AMD64, implementation_name cpython, platform_python_implementation CPython,
        python_version x.y, python_full_version x.y.z, extra. 연산자 == != < <= > >= in not in,
        and or 괄호. python_* 는 버전 비교(3.9 < 3.14), 나머지는 문자열 비교.
        모르는 변수·문법 오류는 MarkerError(ValueError).
    class MarkerError(ValueError)

`sf/release/requirements.py`
    @dataclass(frozen=True) Pin(name, version)       이름은 쓴 그대로
    read_pins(files: Sequence[Path], python: str) -> list[Pin]
        `-r` 을 따라(상대 경로는 그 파일 기준) 읽고 주석(#)·빈 줄 무시, 표지가 대상에서 거짓인
        줄은 뺀다.
        처음 나온 순서, 같은 (정규화 이름, 버전) 은 한 번. `==` 정확 고정이 아닌 줄·모르는
        표지·없는 -r 파일은
        RequirementsError(Exception), 메시지에 문제 줄이 들어간다.
    class RequirementsError(Exception)

`sf/release/ports.py`
    class DownloadFailed(Exception)
    WheelDownloader.download(requirements: Path, dest: Path, python: str, cache_dir: Path) -> None
        requirements = 거른 목록(이름==버전 줄들), python = "x.y.z", cache_dir = 공장 캐시 루트.
    PythonFetcher.fetch(version: str, dest: Path) -> None   dest 에 설치 파일을 쓴다

`sf/adapters/kit_download.py`
    PipWheelDownloader(python: str = sys.executable, runner = run_command)
        download 는 runner([python, "-m", "pip", "download", "--no-deps", "--only-binary=:all:",
        "--platform", "win_amd64", "--python-version", "<x.y.z>", "--implementation", "cp",
        "--abi", "cp<xy>", "-r", <목록>, "-d", <dest>, "--cache-dir", <캐시>/pip]) 를 부른다.
        종료 코드가 0 이 아니면 DownloadFailed(출력 마지막 줄들 포함).
    PythonOrgFetcher(download: Callable[[str, Path], None] = <urllib 로 받기>)
        fetch 는 download(python_installer_url(version), dest). OSError 는 DownloadFailed.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from sf.adapters.kit_download import PipWheelDownloader, PythonOrgFetcher
from sf.gate.scans import classify_license
from sf.release.domain import (
    Component,
    exception_approver,
    judge_wheel,
    kit_exit_code,
    license_from_metadata,
    lock_text,
    missing_dependencies,
    normalize_name,
    python_installer_name,
    python_installer_url,
    sha256sums_text,
)
from sf.release.markers import MarkerError, evaluate_marker
from sf.release.ports import DownloadFailed
from sf.release.requirements import Pin, RequirementsError, read_pins

# ---------------------------------------------------------------- 라이선스 판정


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("MIT", "allowed"),
        ("MIT License", "allowed"),
        ("BSD 3-Clause OR Apache-2.0", "allowed"),
        ("Apache-2.0", "allowed"),
        ("MPL-2.0", "conditional"),
        ("LGPL-3.0-or-later", "conditional"),
        ("GPL-3.0-only", "forbidden"),
        ("GNU General Public License v3", "forbidden"),
        ("AGPL-3.0-only", "forbidden"),
        ("", "unknown"),
        ("UNKNOWN", "unknown"),
        ("Foo-1.0", "unknown"),
    ],
)
def test_classify_license_plain_names_still_work(text: str, expected: str) -> None:
    """T-26, BR-28: 기존 이름 문자열 판정은 그대로."""
    assert classify_license(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("MIT OR GPL-3.0-only", "allowed"),
        ("GPL-3.0-only OR MIT", "allowed"),
        ("MIT OR AGPL-3.0-only", "allowed"),
        ("MPL-2.0 OR GPL-3.0-only", "conditional"),
        ("MIT AND GPL-3.0-only", "forbidden"),
        ("MIT AND MPL-2.0", "conditional"),
        ("MIT AND Foo-1.0", "unknown"),
        ("MIT OR Foo-1.0", "allowed"),
        ("MPL-2.0 AND Foo-1.0", "unknown"),
        ("Foo-1.0 AND GPL-3.0-only", "forbidden"),
        ("MIT AND (BSD-3-Clause OR GPL-2.0-only)", "allowed"),
        ("(MIT OR GPL-2.0-only) AND MPL-2.0", "conditional"),
        ("GPL-2.0-or-later WITH Bootloader-exception", "conditional"),
        ("GPL-3.0-or-later WITH Classpath-exception-2.0", "conditional"),
        ("Apache-2.0 WITH LLVM-exception", "allowed"),
        ("MIT AND GPL-2.0-or-later WITH Bootloader-exception", "conditional"),
    ],
)
def test_classify_license_spdx_expressions(text: str, expected: str) -> None:
    """T-26, BR-28: OR 은 너그러운 쪽, AND 는 엄한 쪽, GPL WITH 예외는 조건부."""
    assert classify_license(text) == expected


# ---------------------------------------------------------------- METADATA


def _meta(*headers: str, body: str = "") -> str:
    return (
        "Metadata-Version: 2.4\nName: demo\nVersion: 1.0\n"
        + "\n".join(headers)
        + ("\n\n" + body if body else "\n")
    )


def test_license_from_metadata_prefers_expression_then_license_then_classifier() -> None:
    """T-26: License-Expression > License > Classifier 순."""
    both = _meta("License: Old Text", "License-Expression: MIT",
                 "Classifier: License :: OSI Approved :: BSD License")  # fmt: skip
    assert license_from_metadata(both) == "MIT"
    assert license_from_metadata(_meta("License: ISC License",
                                       "Classifier: License :: OSI Approved :: MIT License")
                                 ) == "ISC License"  # fmt: skip
    assert (
        license_from_metadata(_meta("Classifier: License :: OSI Approved :: MIT License"))
        == "MIT License"
    )


def test_license_from_metadata_skips_unknown_license_value() -> None:
    """T-26: License: UNKNOWN 이나 빈 값은 없는 것으로 보고 분류자를 본다."""
    text = _meta(
        "License: UNKNOWN", "Classifier: License :: OSI Approved :: Apache Software License"
    )
    assert license_from_metadata(text) == "Apache Software License"
    assert license_from_metadata(_meta("License:")) == ""


def test_license_from_metadata_joins_several_classifiers_strictly() -> None:
    """T-26: 분류자가 여럿이면 AND 로 이어 엄한 쪽을 따른다(설계에 없어 정함)."""
    text = _meta(
        "Classifier: Programming Language :: Python :: 3",
        "Classifier: License :: OSI Approved :: MIT License",
        "Classifier: License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)",
    )
    got = license_from_metadata(text)
    assert got == "MIT License AND Mozilla Public License 2.0 (MPL 2.0)"
    assert classify_license(got) == "conditional"


def test_license_from_metadata_none_and_ignores_body() -> None:
    """T-26: 라이선스 표시가 없으면 빈 문자열. 첫 빈 줄 뒤 본문의 License: 는 읽지 않는다."""
    assert license_from_metadata(_meta()) == ""
    assert license_from_metadata(_meta(body="License: GPL-3.0-only\n")) == ""


def test_license_from_metadata_long_license_text_falls_through_to_classifier() -> None:
    """T-26, 설계 §3.1: License 가 80자 넘거나 여러 줄 전문이면 쓰지 않고 분류자로 넘어간다."""
    long_one = "License: " + "x" * 81
    classifier = "Classifier: License :: OSI Approved :: MIT License"
    assert license_from_metadata(_meta(long_one, classifier)) == "MIT License"
    multi = "License: GNU GENERAL PUBLIC LICENSE\n        Version 2, June 1991"
    assert license_from_metadata(_meta(multi, classifier)) == "MIT License"
    assert license_from_metadata(_meta("License: " + "x" * 80)) == "x" * 80
    assert license_from_metadata(_meta(long_one)) == ""


# ---------------------------------------------------------------- 예외 승인


def _exc(package: str | None, by: str, on: str) -> dict[str, str]:
    row = {"name": "x", "license": "MPL-2.0", "reason": "r", "approved_by": by, "approved_on": on}
    if package is not None:
        row["package"] = package
    return row


def test_exception_approver_needs_both_fields() -> None:
    """T-26, BR-28: approved_by·approved_on 둘 다 채워져야 승인."""
    assert exception_approver("mpl-lib", [_exc("mpl-lib", "이품질", "2027-02-09")]) == "이품질"
    assert exception_approver("mpl-lib", [_exc("mpl-lib", "이품질", "")]) is None
    assert exception_approver("mpl-lib", [_exc("mpl-lib", "", "2027-02-09")]) is None
    assert exception_approver("mpl-lib", [_exc("mpl-lib", "  ", "2027-02-09")]) is None


def test_exception_approver_matches_package_key_normalized() -> None:
    """T-26: package 키로 맞춘다. 키가 없는 예외나 다른 이름은 맞지 않는다. 이름은 정규화해 비교."""
    rows = [_exc(None, "이품질", "2027-02-09"), _exc("other", "이품질", "2027-02-09")]
    assert exception_approver("mpl-lib", rows) is None
    assert exception_approver("MPL_Lib", [_exc("mpl-lib", "이품질", "2027-02-09")]) == "이품질"
    assert exception_approver("mpl-lib", []) is None
    skipped = [_exc("mpl-lib", "", ""), _exc("mpl-lib", "박검토", "2027-02-10")]
    assert exception_approver("mpl-lib", skipped) == "박검토"


def _judge(metadata: str, rows: list[dict[str, str]]) -> Component:
    """납품물(runtime) 판정. 도구(build·gate)의 GPL 은 T-30 에서 조건부가 됐다(test_t30)."""
    return judge_wheel("pyinstaller", "6.0.0", metadata, "runtime", rows)


def test_judge_wheel_without_exception_uses_metadata() -> None:
    """T-26, BR-28: 예외가 없으면 메타데이터 라이선스로 판정, 조건부는 승인 없음."""
    got = _judge("GNU General Public License v2 (GPLv2)", [])
    assert (got.verdict, got.license, got.approved_by, got.metadata_license) == (
        "forbidden", "GNU General Public License v2 (GPLv2)", None, None)  # fmt: skip
    assert (got.name, got.version, got.source, got.use) == (
        "pyinstaller",
        "6.0.0",
        "wheel",
        "runtime",
    )
    assert _judge("MPL-2.0", []).verdict == "conditional"
    assert _judge("MIT", []).approved_by is None


def _lic(package: str, license: str, by: str = "이품질", on: str = "2027-02-09") -> dict[str, str]:
    return {**_exc(package, by, on), "license": license}


def test_judge_wheel_exception_license_replaces_verdict() -> None:
    """T-26, 설계 §3.1: package 가 같은 예외의 license 로 다시 판정한다."""
    gpl = "GNU General Public License v2 (GPLv2)"
    boot = "GPL-2.0-or-later WITH Bootloader-exception"
    ok = _judge(gpl, [_lic("PyInstaller", boot)])
    assert (ok.verdict, ok.license, ok.metadata_license, ok.approved_by) == (
        "conditional", boot, gpl, "이품질")  # fmt: skip
    pending = _judge(gpl, [_lic("pyinstaller", boot, "", "")])
    assert (pending.verdict, pending.approved_by, pending.license) == ("conditional", None, boot)
    half = _judge(gpl, [_lic("pyinstaller", boot, "이품질", "")])
    assert half.approved_by is None
    still_bad = _judge("MIT", [_lic("pyinstaller", "GPL-3.0-only")])
    assert still_bad.verdict == "forbidden" and still_bad.approved_by is None
    allowed = _judge(gpl, [_lic("pyinstaller", "GPL-2.0-or-later OR Apache-2.0", "", "")])
    assert (allowed.verdict, allowed.approved_by, allowed.metadata_license) == (
        "allowed",
        None,
        gpl,
    )
    other = _judge(gpl, [_lic("other", "MIT")])
    assert other.verdict == "forbidden" and other.metadata_license is None


def test_judge_wheel_unknown_metadata_can_be_fixed_by_exception() -> None:
    """T-26: 메타데이터가 비어 불명이어도 사람이 확인한 예외 라이선스로 판정한다."""
    assert _judge("", []).verdict == "unknown"
    fixed = _judge("", [_lic("pyinstaller", "MIT", "", "")])
    assert (fixed.verdict, fixed.license, fixed.metadata_license) == ("allowed", "MIT", "")


# ---------------------------------------------------------------- 종료 코드


def _comp(verdict: str, approved_by: str | None = None, name: str = "c") -> Component:
    return Component(name, "1.0", "L", "wheel", "runtime", verdict, approved_by)  # type: ignore[arg-type]


def test_kit_exit_code_priority() -> None:
    """T-26, BR-28: 금지 1 > 불명 2 > 승인 없는 조건부 2 > 0."""
    assert kit_exit_code([]) == 0
    assert kit_exit_code([_comp("allowed")]) == 0
    assert kit_exit_code([_comp("conditional", "이품질")]) == 0
    assert kit_exit_code([_comp("conditional")]) == 2
    assert kit_exit_code([_comp("unknown")]) == 2
    assert kit_exit_code([_comp("forbidden")]) == 1
    assert kit_exit_code([_comp("unknown"), _comp("conditional"), _comp("forbidden")]) == 1
    assert kit_exit_code([_comp("conditional"), _comp("unknown")]) == 2
    assert kit_exit_code([_comp("conditional", "이품질"), _comp("allowed")]) == 0


# ---------------------------------------------------------------- 해시 목록·lock


def test_sha256sums_text_sorted_slashes_without_itself() -> None:
    """T-26, BR-18: 정렬·슬래시 경로, 자기 자신(SHA256SUMS) 제외, 줄바꿈으로 끝."""
    h = {"wheelhouse/b.whl": "b" * 64, "src\\a.py": "a" * 64, "SHA256SUMS": "f" * 64,
         "build.ps1": "c" * 64, "src/z.py": "d" * 64}  # fmt: skip
    assert sha256sums_text(h) == (
        f"{'c' * 64}  build.ps1\n"
        f"{'a' * 64}  src/a.py\n"
        f"{'d' * 64}  src/z.py\n"
        f"{'b' * 64}  wheelhouse/b.whl\n"
    )


def test_lock_text_lines_sorted_by_name() -> None:
    """T-26, BR-18: 이름==버전 --hash=sha256:해시, 이름 순."""
    got = lock_text([("pytest", "8.0.0", "b" * 64), ("Django", "5.2.1", "a" * 64)])
    assert (
        got == f"Django==5.2.1 --hash=sha256:{'a' * 64}\npytest==8.0.0 --hash=sha256:{'b' * 64}\n"
    )
    assert lock_text([]) == ""


def test_name_and_python_installer_helpers() -> None:
    """T-26: 이름 정규화와 설치 파일 이름·주소."""
    assert normalize_name("Typing_Extensions.Foo") == "typing-extensions-foo"
    assert python_installer_name("3.14.2") == "python-3.14.2-amd64.exe"
    assert python_installer_url("3.14.2") == (
        "https://www.python.org/ftp/python/3.14.2/python-3.14.2-amd64.exe"
    )


# ---------------------------------------------------------------- 표지 평가기


@pytest.mark.parametrize(
    "marker",
    [
        'sys_platform == "win32"',
        "sys_platform == 'win32'",
        '"win32" == sys_platform',
        'platform_system == "Windows"',
        'os_name == "nt"',
        'platform_machine == "AMD64"',
        'implementation_name == "cpython"',
        'platform_python_implementation == "CPython"',
        'sys_platform != "darwin"',
        '"win" in sys_platform',
        '"linux" not in sys_platform',
        'python_version >= "3.11"',
        'python_version > "3.9"',
        'python_version == "3.14"',
        'python_full_version == "3.14.2"',
        'python_full_version != "3.14.0"',
        'python_full_version >= "3.14.2"',
        'python_full_version < "3.14.10"',
        'extra == ""',
        'sys_platform == "win32" and python_version >= "3.8"',
        'sys_platform == "darwin" or os_name == "nt"',
        '(sys_platform == "darwin" or sys_platform == "win32") and python_version > "3.10"',
        'python_version < "3.9" or python_version >= "3.14"',
        'sys_platform == "win32" and (python_version < "3.9" or os_name == "nt")',
    ],
)
def test_evaluate_marker_true_for_windows_target(marker: str) -> None:
    """T-26, BR-18: Windows 대상(3.14.2)에서 참인 표지."""
    assert evaluate_marker(marker, "3.14.2") is True


@pytest.mark.parametrize(
    "marker",
    [
        'sys_platform == "darwin"',
        'sys_platform == "linux"',
        'platform_system == "Darwin"',
        'os_name == "posix"',
        'platform_machine == "x86_64"',
        'implementation_name == "pypy"',
        'python_version < "3.11"',
        'python_version < "3.9"',
        'python_version == "3.9"',
        'python_full_version == "3.14.0"',
        'extra == "test"',
        '"darwin" in sys_platform',
        '"win" not in sys_platform',
        'sys_platform == "win32" and python_version < "3.9"',
        'sys_platform == "darwin" or os_name == "posix"',
        '(sys_platform == "darwin" or sys_platform == "win32") and python_version < "3.10"',
    ],
)
def test_evaluate_marker_false_for_windows_target(marker: str) -> None:
    """T-26, BR-18: Windows 대상(3.14.2)에서 거짓인 표지."""
    assert evaluate_marker(marker, "3.14.2") is False


def test_evaluate_marker_uses_given_python_and_extra() -> None:
    """T-26: 대상 파이썬 버전과 extra 를 인자로 받는다. 버전은 문자열이 아니라 버전 비교."""
    assert evaluate_marker('python_version < "3.10"', "3.9.1") is True
    assert evaluate_marker('python_version < "3.10"', "3.14.2") is False
    assert evaluate_marker('python_full_version >= "3.9.5"', "3.9.1") is False
    assert evaluate_marker('extra == "test"', "3.14.2", "test") is True


@pytest.mark.parametrize(
    "marker",
    [
        'unknown_var == "x"',
        "sys_platform ==",
        'sys_platform = "win32"',
        '(sys_platform == "win32"',
        'sys_platform == "win32")',
        'sys_platform == "win32" xor os_name == "nt"',
        '"win32"',
        "",
        "sys_platform == win32",
        'sys_platform == "win32',
    ],
)
def test_evaluate_marker_rejects_unknown_or_malformed(marker: str) -> None:
    """T-26: 모르는 변수·문법은 MarkerError (명령에서는 종료 3)."""
    with pytest.raises(MarkerError):
        evaluate_marker(marker, "3.14.2")


# ---------------------------------------------------------------- 요구 파일 읽기


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_read_pins_follows_r_relative_filters_markers_and_dedups(tmp_path: Path) -> None:
    """T-26, BR-18: -r 은 그 파일 기준 상대 경로, 주석·빈 줄 무시, 표지 거짓은 뺀다, 중복은 한
    번."""
    _write(tmp_path / "backend" / "base.txt", "# 실행\nDjango==5.2.1\n\nasgiref==3.9.0  # 비동기\n")
    _write(tmp_path / "backend" / "dev.txt", "-r base.txt\npytest==8.0.0\nDjango==5.2.1\n")
    build = _write(
        tmp_path / "packaging" / "req.txt",
        "-r ../backend/base.txt\n"
        "pyinstaller==6.0.0\n"
        'macholib==1.16.4; sys_platform == "darwin"\n'
        'pefile==2024.8.26 ; sys_platform == "win32"\n',
    )
    got = read_pins([tmp_path / "backend" / "dev.txt", build], "3.14.2")
    assert got == [
        Pin("Django", "5.2.1"),
        Pin("asgiref", "3.9.0"),
        Pin("pytest", "8.0.0"),
        Pin("pyinstaller", "6.0.0"),
        Pin("pefile", "2024.8.26"),
    ]


@pytest.mark.parametrize(
    "line",
    ["Django>=5.2", "Django", "Django~=5.2", "Django==5.*", "Django<=5.2.1", "git+https://x/y.git"],
)
def test_read_pins_rejects_unpinned(tmp_path: Path, line: str) -> None:
    """T-26, BR-18: == 정확 고정이 아닌 줄은 오류, 메시지에 그 줄."""
    req = _write(tmp_path / "r.txt", f"ok==1.0\n{line}\n")
    with pytest.raises(RequirementsError) as info:
        read_pins([req], "3.14.2")
    assert line in str(info.value)


def test_read_pins_rejects_unknown_marker_and_missing_include(tmp_path: Path) -> None:
    """T-26: 모르는 표지 변수와 없는 -r 파일도 오류."""
    bad = _write(tmp_path / "a.txt", 'foo==1.0; nothing == "x"\n')
    with pytest.raises(RequirementsError, match="nothing"):
        read_pins([bad], "3.14.2")
    gone = _write(tmp_path / "b.txt", "-r nope.txt\n")
    with pytest.raises(RequirementsError, match="nope.txt"):
        read_pins([gone], "3.14.2")


# ---------------------------------------------------------------- 간접 의존성 검사


def test_missing_dependencies_evaluates_requires_dist_for_target() -> None:
    """T-26, BR-18: Windows 대상·extra 없음에서 필요한데 wheelhouse 에 없는 이름만."""
    requires = [
        "asgiref (>=3.8,<4)",
        "sqlparse>=0.5.0",
        "tzdata; sys_platform == 'win32'",
        "colorama; sys_platform == 'darwin'",
        "pytest>=7; extra == 'test'",
        "Typing_Extensions>=4",
        "requests[socks]>=2 ; python_version >= '3.8'",
    ]
    got = missing_dependencies(requires, {"asgiref", "tzdata"}, "3.14.2")
    assert got == ["requests", "sqlparse", "typing-extensions"]
    assert missing_dependencies([], set(), "3.14.2") == []
    assert missing_dependencies(["asgiref>=3"], {"asgiref"}, "3.14.2") == []


def test_missing_dependencies_treats_pip_as_venv_provided() -> None:
    """T-26 실측: pip_api 가 조건 없이 pip 를 요구한다. pip 는 venv 가 늘 넣으므로 빠지지 않았다."""
    assert missing_dependencies(["pip", "colorama; sys_platform == 'win32'"], set(), "3.14.2") == [
        "colorama"
    ]


# ---------------------------------------------------------------- 다운로더 어댑터


class FakeRunner:
    def __init__(self, code: int = 0, out: str = "", err: str = "") -> None:
        self.calls: list[list[str]] = []
        self.result = (code, out, err)

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        return subprocess.CompletedProcess(args, self.result[0], self.result[1], self.result[2])


def _after(args: list[str], flag: str) -> str:
    return args[args.index(flag) + 1]


def test_pip_downloader_builds_target_platform_command(tmp_path: Path) -> None:
    """T-26, A-05: Windows 대상 인자, --no-deps, x.y.z 전체 --python-version, 캐시는 <캐시>/pip."""
    runner = FakeRunner()
    req = tmp_path / "pins.txt"
    dest = tmp_path / "kit" / "wheelhouse"
    cache = tmp_path / "cache"
    PipWheelDownloader("/x/python", runner).download(req, dest, "3.14.2", cache)
    (args,) = runner.calls
    assert args[:4] == ["/x/python", "-m", "pip", "download"]
    assert "--no-deps" in args and "--only-binary=:all:" in args
    assert _after(args, "--platform") == "win_amd64"
    assert _after(args, "--python-version") == "3.14.2"
    assert _after(args, "--implementation") == "cp"
    assert _after(args, "--abi") == "cp314"
    assert _after(args, "-r") == str(req)
    assert _after(args, "-d") == str(dest)
    assert _after(args, "--cache-dir") == str(cache / "pip")
    assert args.count("-r") == 1


def test_pip_downloader_failure_carries_last_output_lines(tmp_path: Path) -> None:
    """T-26: pip 이 실패하면 DownloadFailed, 출력 마지막 줄이 메시지에."""
    runner = FakeRunner(1, "Collecting x\n", "ERROR: No matching distribution found for fooz\n")
    with pytest.raises(DownloadFailed, match="No matching distribution found for fooz"):
        PipWheelDownloader("/x/python", runner).download(
            tmp_path / "p.txt", tmp_path / "w", "3.14.2", tmp_path / "c"
        )


def test_python_org_fetcher_uses_official_url_and_wraps_errors(tmp_path: Path) -> None:
    """T-26: 공식 주소에서 받고, 네트워크 오류는 DownloadFailed."""
    seen: list[tuple[str, Path]] = []
    dest = tmp_path / "python" / "python-3.14.2-amd64.exe"
    PythonOrgFetcher(lambda url, to: seen.append((url, to))).fetch("3.14.2", dest)
    assert seen == [("https://www.python.org/ftp/python/3.14.2/python-3.14.2-amd64.exe", dest)]

    def broken(url: str, to: Path) -> None:
        raise OSError("연결 안 됨")

    with pytest.raises(DownloadFailed, match="연결 안 됨"):
        PythonOrgFetcher(broken).fetch("3.14.2", dest)


@pytest.mark.skipif(os.environ.get("SF_NETWORK_TESTS") != "1", reason="SF_NETWORK_TESTS=1 일 때만")
def test_pip_downloader_real_network_pure_python_wheel(tmp_path: Path) -> None:
    """T-26: 실제 pip 로 순수 파이썬 wheel 하나를 Windows 대상으로 받는다 (네트워크 시험)."""
    req = _write(tmp_path / "pins.txt", "six==1.16.0\n")
    dest = tmp_path / "wheelhouse"
    PipWheelDownloader().download(req, dest, "3.14.2", tmp_path / "cache")
    assert [p.name for p in dest.glob("*.whl")] == ["six-1.16.0-py2.py3-none-any.whl"]
