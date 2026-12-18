"""스웨거 목 서버 어댑터: MockServer 구현 (T-25, F-13, AC-13.1, 아키텍처 §8 Prism).

`prism mock` 으로 docs/7-swagger.json 의 예시 응답을 127.0.0.1 에서만 낸다(NFR-03).
로컬 파일만 읽으므로 네트워크가 끊겨도 뜬다.
"""

from __future__ import annotations

import shutil
import socket
import subprocess  # nosec B404
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO

from sf.production.ports import MockUnavailable

SWAGGER = Path("docs") / "7-swagger.json"
MOCK_HOST = "127.0.0.1"
MOCK_PORT = 4010
START_TIMEOUT = 30.0
_LOG_TAIL = 20


def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


class PrismMock:
    """프로젝트의 docs/7-swagger.json 으로 Prism 목 서버를 띄우고 끈다."""

    def __init__(
        self,
        root: Path,
        port: int = MOCK_PORT,
        which: Callable[[str], str | None] = shutil.which,
        probe: Callable[[str, int], bool] = port_open,
    ) -> None:
        self._spec = root / SWAGGER
        self._port = port
        self._which = which
        self._probe = probe
        self._proc: subprocess.Popen[bytes] | None = None
        self._log: IO[bytes] | None = None

    def _command(self) -> list[str]:
        prism = self._which("prism")
        if prism is None:
            raise MockUnavailable("prism 명령이 없습니다 (docs/env.md, npm @stoplight/prism-cli)")
        if not self._spec.is_file():
            raise MockUnavailable(f"{SWAGGER} 가 없습니다")
        if self._probe(MOCK_HOST, self._port):
            raise MockUnavailable(f"{MOCK_HOST}:{self._port} 를 이미 다른 프로그램이 씁니다")
        return [prism, "mock", "-h", MOCK_HOST, "-p", str(self._port), str(self._spec)]

    def start(self, log: Path) -> str:
        command = self._command()
        log.parent.mkdir(parents=True, exist_ok=True)
        self._log = log.open("wb")
        self._proc = subprocess.Popen(  # nosec B603
            command, stdout=self._log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL
        )
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                break
            if self._probe(MOCK_HOST, self._port):
                return f"http://{MOCK_HOST}:{self._port}"
            time.sleep(0.2)
        self.stop()
        tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-_LOG_TAIL:]
        raise MockUnavailable("Prism 이 뜨지 않았습니다: " + (" / ".join(tail) or "출력 없음"))

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()
        self._proc = None
        if self._log is not None:
            self._log.close()
            self._log = None
