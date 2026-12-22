"""T-23 앱 서버 소켓 가드 테스트 (sitecustomize).

관련: T-23, PRD §7.2 검사 15(실행), NFR-07, AC-17.2.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
실제로 밖으로 나가지 않도록 문서용 주소 192.0.2.1(TEST-NET-1)과 이름 *.invalid 만 쓴다.

인터페이스: `sf.adapters.e2e_gate.guard_dir()` 가 돌려주는 폴더에
`sitecustomize.py`(표준 라이브러리만 사용)가 있다.
그 폴더를 PYTHONPATH 로 켠 하위 파이썬에서, 127.0.0.1·::1·localhost 밖으로의
`socket.connect`·`create_connection`·`getaddrinfo` 는 OSError 로 막히고 환경 변수 SF_NET_LOG 가
가리키는 파일에 `server <대상>` 한 줄이 덧붙는다. 루프백은 막지도 적지도 않는다.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from sf.adapters.e2e_gate import guard_dir


def _child(code: str, log: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(guard_dir()), "SF_NET_LOG": str(log)}
    return subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60,
        check=False,
    )  # fmt: skip


def _lines(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_guard_folder_has_stdlib_only_sitecustomize() -> None:
    source = (guard_dir() / "sitecustomize.py").read_text(encoding="utf-8")
    assert "import sf" not in source and "from sf" not in source


EXTERNAL = {
    "create_connection": "socket.create_connection(('192.0.2.1', 80), timeout=1)",
    "connect": "socket.socket().connect(('192.0.2.1', 80))",
    "getaddrinfo": "socket.getaddrinfo('example.invalid', 80)",
}


@pytest.mark.parametrize("name", sorted(EXTERNAL))
def test_guard_blocks_external_and_logs_server_line(tmp_path: Path, name: str) -> None:
    """T-23: 외부 주소·이름 연결은 OSError, SF_NET_LOG 에 `server ...` 가 적힌다."""
    log = tmp_path / "net-blocked.log"
    code = (
        "import socket\n"
        "try:\n"
        f"    {EXTERNAL[name]}\n"
        "except OSError as exc:\n"
        "    print('blocked', type(exc).__name__)\n"
        "else:\n"
        "    print('connected')\n"
    )
    done = _child(code, log)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("blocked")
    lines = _lines(log)
    assert len(lines) >= 1 and all(line.startswith("server ") for line in lines)
    target = "example.invalid" if name == "getaddrinfo" else "192.0.2.1"
    assert target in lines[0]


def test_guard_blocks_without_waiting_for_timeout(tmp_path: Path) -> None:
    """T-23: 막은 연결은 실제 시도 없이 바로 실패한다(시간 제한 5초 안에, 가드 없으면 걸림)."""
    log = tmp_path / "net-blocked.log"
    code = (
        "import socket, time\n"
        "start = time.monotonic()\n"
        "try:\n"
        "    socket.create_connection(('192.0.2.1', 80), timeout=30)\n"
        "except OSError:\n"
        "    pass\n"
        "print(time.monotonic() - start < 5)\n"
    )
    assert _child(code, log).stdout.strip() == "True"


@pytest.fixture
def listener() -> Iterator[socket.socket]:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(8)  # 받아 주지 않고 두 번 연결하므로 대기열을 넉넉히 (macOS)
    yield server
    server.close()


def test_guard_allows_loopback_and_logs_nothing(tmp_path: Path, listener: socket.socket) -> None:
    """T-23: 127.0.0.1 연결과 localhost 이름 풀이는 되고, 로그에 아무것도 적지 않는다."""
    log = tmp_path / "net-blocked.log"
    port = listener.getsockname()[1]
    code = (
        "import socket\n"
        f"c = socket.create_connection(('127.0.0.1', {port}), timeout=5)\n"
        "c.close()\n"
        f"s = socket.socket(); s.connect(('127.0.0.1', {port})); s.close()\n"
        f"print(len(socket.getaddrinfo('localhost', {port})) > 0)\n"
    )
    done = _child(code, log)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "True"
    assert _lines(log) == []


def test_guard_appends_one_line_per_attempt(tmp_path: Path) -> None:
    """T-23, 검사 15: 시도마다 한 줄씩 덧붙는다(기존 줄을 지우지 않는다)."""
    log = tmp_path / "net-blocked.log"
    log.write_text("browser http://example.invalid/a.js\n", encoding="utf-8")
    code = (
        "import socket\n"
        "for _ in range(2):\n"
        "    try:\n"
        "        socket.create_connection(('192.0.2.1', 80), timeout=1)\n"
        "    except OSError:\n"
        "        pass\n"
    )
    _child(code, log)
    lines = _lines(log)
    assert lines[0] == "browser http://example.invalid/a.js"
    assert len(lines) == 3 and all(line.startswith("server ") for line in lines[1:])
