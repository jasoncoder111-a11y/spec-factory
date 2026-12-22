"""공장 소켓 가드 (T-23, PRD §7.2 검사 15 실행, NFR-07, AC-17.2, 7-cli-spec §4).

`sf gate e2e` 가 이 폴더를 PYTHONPATH 맨 앞에 붙인다. 그 환경을 물려받은 파이썬 프로세스(E2E 의
pytest, conftest 가 띄우는 앱 서버)는 시작할 때 이 파일을 읽고, 127.0.0.1·::1·localhost 밖으로의
socket.connect·connect_ex·create_connection 과 외부 이름 풀이(getaddrinfo·gethostbyname)를
실제로 시도하지 않고 OSError 로 막는다. 막을 때마다 환경 변수 SF_NET_LOG 가 가리키는 파일에
`server <대상>` 한 줄을 덧붙인다. 관리자 권한이 필요 없고, 파이썬 밖 프로그램의 연결은 잡지 못한다.

표준 라이브러리만 쓴다(공장 패키지를 불러오지 않는다). 원래 있던 sitecustomize 는 이어서 읽는다.
"""

from __future__ import annotations

import errno
import importlib.machinery
import importlib.util
import ipaddress
import os
import socket
import sys
from collections.abc import Callable
from typing import Any

_LOG_ENV = "SF_NET_LOG"
_LOCAL_NAMES = frozenset({"localhost", "localhost.", "ip6-localhost", "ip6-loopback"})
_HERE = os.path.dirname(os.path.abspath(__file__))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


def _is_loopback(host: str) -> bool:
    if host.lower() in _LOCAL_NAMES:
        return True
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return bool(address.is_loopback or (mapped is not None and mapped.is_loopback))


def _record(target: str) -> None:
    path = os.environ.get(_LOG_ENV)
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as log:
            log.write(f"server {target}\n")
    except OSError:
        pass


def _blocked_address(address: object) -> str | None:
    """막을 주소면 기록할 대상 문자열. 유닉스 소켓 경로·루프백은 None."""
    if not isinstance(address, tuple) or len(address) < 2:
        return None
    host = str(address[0])
    if _is_loopback(host):
        return None
    return f"[{host}]:{address[1]}" if ":" in host else f"{host}:{address[1]}"


def _refuse(target: str) -> OSError:
    _record(target)
    return OSError(errno.ENETUNREACH, f"sf gate e2e 가 외부 연결을 막았습니다: {target}")


_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo
_real_gethostbyname = socket.gethostbyname
_real_gethostbyname_ex = socket.gethostbyname_ex


def _connect(self: socket.socket, address: Any) -> None:
    target = _blocked_address(address)
    if target is not None:
        raise _refuse(target)
    _real_connect(self, address)


def _connect_ex(self: socket.socket, address: Any) -> int:
    target = _blocked_address(address)
    if target is not None:
        _record(target)
        return errno.ENETUNREACH
    return _real_connect_ex(self, address)


def _name_allowed(host: object) -> bool:
    """이름 풀이를 허용하는가. 비어 있음(바인드용)·IP 글자·localhost 만 허용한다."""
    if host is None:
        return True
    text = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
    return not text or _is_ip(text) or _is_loopback(text)


def _name_refused(host: object, port: object = None) -> socket.gaierror:
    text = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
    _record(text if port is None else f"{text}:{port}")
    return socket.gaierror(socket.EAI_NONAME, f"sf gate e2e 가 외부 이름 풀이를 막았습니다: {text}")


def _getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
    if not _name_allowed(host):
        raise _name_refused(host, port)
    return _real_getaddrinfo(host, port, *args, **kwargs)


def _gethostbyname(host: str) -> str:
    if not _name_allowed(host):
        raise _name_refused(host)
    return _real_gethostbyname(host)


def _gethostbyname_ex(host: str) -> tuple[str, list[str], list[str]]:
    if not _name_allowed(host):
        raise _name_refused(host)
    return _real_gethostbyname_ex(host)


def _install() -> None:
    patches: dict[str, Callable[..., Any]] = {
        "getaddrinfo": _getaddrinfo,
        "gethostbyname": _gethostbyname,
        "gethostbyname_ex": _gethostbyname_ex,
    }
    methods: dict[str, Callable[..., Any]] = {"connect": _connect, "connect_ex": _connect_ex}
    for name, function in patches.items():
        setattr(socket, name, function)
    for name, function in methods.items():
        setattr(socket.socket, name, function)


def _chain_next_sitecustomize() -> None:
    """이 가드가 가린 원래 sitecustomize(가상환경·배포판)가 있으면 이어서 실행한다."""
    rest = [p for p in sys.path if os.path.abspath(p or os.curdir) != _HERE]
    spec = importlib.machinery.PathFinder.find_spec("sitecustomize", rest)
    if spec is None or spec.loader is None:
        return
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


_install()
_chain_next_sitecustomize()
