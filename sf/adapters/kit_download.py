"""빌드 묶음 내려받기 어댑터: PyPI 의 Windows wheel·python.org 의 설치 파일 (T-26, A-05).

외부 연결은 이 둘뿐이다(아키텍처 §6 네트워크). 받은 것은 공장 캐시(<캐시>/pip, <캐시>/python)에
둔다.
"""

from __future__ import annotations

import shutil
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

from sf.adapters.process import Runner, run_command
from sf.release.domain import python_installer_url
from sf.release.ports import DownloadFailed

PIP_LOG = "pip-download.log"
_TAIL_LINES = 15
_TIMEOUT_SECONDS = 120


def _abi(python: str) -> str:
    major, minor = python.split(".")[:2]
    return f"cp{major}{minor}"


class PipWheelDownloader:
    """공장 파이썬의 pip 으로 win_amd64·cp<xy> wheel 을 받는다. 의존성은 따라가지 않는다(--no-deps).

    pip 출력은 거른 목록 옆 pip-download.log 에 남긴다(기록 폴더).
    """

    def __init__(self, python: str = sys.executable, runner: Runner = run_command) -> None:
        self._python = python
        self._run = runner

    def download(self, requirements: Path, dest: Path, python: str, cache_dir: Path) -> None:
        args = [self._python, "-m", "pip", "download", "--no-deps", "--only-binary=:all:",
                "--platform", "win_amd64", "--python-version", python, "--implementation", "cp",
                "--abi", _abi(python), "-r", str(requirements), "-d", str(dest),
                "--cache-dir", str(cache_dir / "pip")]  # fmt: skip
        result = self._run(args)
        output = (result.stdout or "") + (result.stderr or "")
        log = requirements.with_name(PIP_LOG)
        if log.parent.is_dir():
            log.write_text(output, encoding="utf-8")
        if result.returncode != 0:
            tail = [line for line in output.splitlines() if line.strip()][-_TAIL_LINES:]
            raise DownloadFailed("\n".join(tail) or f"pip download 종료 코드 {result.returncode}")


def urlopen_download(url: str, dest: Path) -> None:
    """https 주소를 dest 에 받는다. 다 받은 뒤에 이름을 바꿔 반쯤 받은 파일이 캐시에 남지 않는다."""
    if not url.startswith("https://"):
        raise OSError(f"https 주소가 아닙니다: {url}")
    partial = dest.with_name(dest.name + ".part")
    try:
        with (
            urllib.request.urlopen(url, timeout=_TIMEOUT_SECONDS) as response,  # nosec B310
            partial.open("wb") as out,
        ):
            shutil.copyfileobj(response, out)
        partial.replace(dest)
    finally:
        partial.unlink(missing_ok=True)


class PythonOrgFetcher:
    """python.org 공식 주소에서 Windows 용 Python 설치 파일을 받는다."""

    def __init__(self, download: Callable[[str, Path], None] = urlopen_download) -> None:
        self._download = download

    def fetch(self, version: str, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._download(python_installer_url(version), dest)
        except OSError as exc:
            raise DownloadFailed(str(exc)) from exc
