"""이슈 관문의 공장 자체 검사 (T-15, PRD §7.2 검사 2·9·10·11·15).

커버리지 합계 읽기(2), 비밀값(9), 의존성 라이선스 분류(10), 추적성(11), 외부 연결 주소(15).
순수 함수만 둔다. 표준 라이브러리 외 의존 없음.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from sf.gate.protection import is_test_file

COVERAGE_MIN = 80.0
LicenseClass = Literal["allowed", "conditional", "forbidden", "unknown"]

_TOTAL_RE = re.compile(r"^TOTAL\b.*?(\d+(?:\.\d+)?)%\s*$", re.M)
_SECRET_PATTERNS = (
    ("AWS 접근 키", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("개인 키", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("GitHub 토큰", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("Slack 토큰", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    (
        "비밀값 대입",
        re.compile(
            r"(?i)\b(password|passwd|secret|secret_key|api_key|apikey|token|access_key)\b"
            r"\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']"
        ),
    ),
)
_URL_RE = re.compile(r"\b(?:https?|wss?)://([^/\s\"'<>):]+)")
# 스킴 없는 주소(//cdn.host/x): 따옴표·괄호·= 바로 뒤에서만 본다. 정수 나눗셈 a//b 는 아님 (T-22).
_RELATIVE_URL_RE = re.compile(r"""[\"'(=]\s*//([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)""")
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "[::1]", "testserver"})  # nosec B104
_LOCAL_SUFFIXES = (".localhost", ".test", ".invalid", ".example", "example.com", "example.org")
_SCANNED_SUFFIXES = frozenset(
    {".py", ".html", ".js", ".mjs", ".css", ".json", ".toml", ".cfg", ".ini", ".txt", ".yaml",
     ".yml"}
)  # fmt: skip
_COMMENT_PREFIXES = ("#", "//", "/*", "*", ";")

# pip-licenses 의 라이선스 문자열 → 허용 목록 분류 (license-allowlist.toml, NFR-08, BR-28)
_FORBIDDEN = ("AGPL", "SSPL", "NON-COMMERCIAL", "NONCOMMERCIAL")
_CONDITIONAL = ("LGPL", "LESSER GENERAL", "MPL", "MOZILLA")
_ALLOWED = ("MIT", "BSD", "ISC", "APACHE", "PSF", "PYTHON SOFTWARE", "ZPL", "ZOPE", "PUBLIC DOMAIN",
            "UNLICENSE", "CC0", "OFL", "HPND", "0BSD")  # fmt: skip


@dataclass(frozen=True)
class ScanFinding:
    """자체 검사에서 찾은 문제 하나."""

    check_no: int
    path: str
    line: int | None
    message: str


def coverage_total(report: str) -> float | None:
    """coverage report 출력의 TOTAL 줄에서 백분율을 읽는다."""
    match = _TOTAL_RE.search(report)
    return float(match.group(1)) if match else None


# 공장·도구 설정 파일. 납품물이 아니고 실행 중 연결하지 않는다.
_TOOL_CONFIGS = frozenset({"opencode.json", "sf.toml", "license-allowlist.toml"})


def _scanned(path: str) -> bool:
    p = PurePosixPath(path)
    if path in _TOOL_CONFIGS:
        return False
    return p.suffix in _SCANNED_SUFFIXES and not ({"docs", ".sf", "node_modules"} & set(p.parts))


def secret_findings(files: Mapping[str, str]) -> list[ScanFinding]:
    """코드·설정의 비밀값 패턴 (검사 9). 테스트 파일의 지어낸 값은 보지 않는다."""
    found = []
    for path, text in files.items():
        if not _scanned(path) or is_test_file(path):
            continue
        for n, line in enumerate(text.splitlines(), start=1):
            for name, pattern in _SECRET_PATTERNS:
                if pattern.search(line):
                    found.append(ScanFinding(9, path, n, f"{name} 패턴"))
    return found


def _local(host: str) -> bool:
    host = host.lower()
    return host in _LOCAL_HOSTS or host.endswith(_LOCAL_SUFFIXES) or host.startswith("127.")


def external_url_findings(files: Mapping[str, str]) -> list[ScanFinding]:
    """외부 주소 참조 (검사 15, NFR-03·07, AC-17.2). 스킴 없는 //호스트 도 본다.

    주석 줄과 localhost·예시 도메인은 뺀다.
    """
    found = []
    for path, text in files.items():
        if not _scanned(path):
            continue
        for n, line in enumerate(text.splitlines(), start=1):
            if line.strip().startswith(_COMMENT_PREFIXES):
                continue
            for host in _URL_RE.findall(line) + _RELATIVE_URL_RE.findall(line):
                if not _local(host):
                    found.append(ScanFinding(15, path, n, f"외부 주소: {host}"))
    return found


def trace_findings(changed: Mapping[str, str], related: Sequence[str]) -> list[ScanFinding]:
    """바뀐 테스트가 이슈의 관련 ID(작업 번호 포함)를 하나 이상 적었는가 (검사 11)."""
    tests = {path: text for path, text in changed.items() if is_test_file(path)}
    if not tests:
        return [ScanFinding(11, "-", None, "이 이슈에서 바뀐 테스트가 없음")]
    # 빈 파일(테스트 패키지의 __init__.py 등)은 적을 것이 없다 (T-21 시범에서 확인)
    tests = {path: text for path, text in tests.items() if text.strip()}
    if not tests:
        return [ScanFinding(11, "-", None, "이 이슈에서 바뀐 테스트가 없음")]
    keys = [k for k in related if k]
    return [
        ScanFinding(11, path, None, f"관련 ID({', '.join(keys) or '없음'})를 적지 않음")
        for path, text in tests.items()
        if not any(re.search(rf"(?<![A-Za-z0-9-]){re.escape(k)}(?![0-9])", text) for k in keys)
    ]


def classify_license(name: str) -> LicenseClass:
    """pip-licenses 의 라이선스 이름을 허용·조건부·금지·불명으로 나눈다."""
    upper = name.upper()
    if not upper.strip() or upper.strip() in {"UNKNOWN", "UNKNOWN LICENSE"}:
        return "unknown"
    if any(word in upper for word in _FORBIDDEN):
        return "forbidden"
    if any(word in upper for word in _CONDITIONAL):
        return "conditional"
    if "GPL" in upper or "GENERAL PUBLIC" in upper:
        return "forbidden"
    if any(word in upper for word in _ALLOWED):
        return "allowed"
    return "unknown"


def license_findings(packages: Iterable[tuple[str, str]]) -> Iterator[ScanFinding]:
    """금지·불명 라이선스 의존성 (검사 10). 조건부는 사람 승인 대상이라 따로 본다."""
    for package, license_name in packages:
        kind = classify_license(license_name)
        if kind in ("forbidden", "unknown"):
            label = "금지" if kind == "forbidden" else "불명"
            yield ScanFinding(10, package, None, f"{label} 라이선스: {license_name or '없음'}")
