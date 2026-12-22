"""E2E 서버용 Django 설정 (공장 템플릿, T-23). config.settings.dev 를 가져오되 데이터 폴더만 바꾼다.

E2E_DATA_DIR 환경 변수가 없으면 바로 실패한다. backend/.data/ 는 읽지도 쓰지도 않는다.
127.0.0.1·::1 밖으로 나가는 소켓 연결은 예외로 막고, SF_NET_LOG 가 있으면 `server <대상>` 을 적는다.
`sf gate e2e` 는 공장 소켓 가드도 함께 넣는다(이름 풀이까지 막는다). 이 설정의 차단은 공장 없이
pytest 를 직접 돌릴 때도 바깥 연결이 없음을 지키기 위한 것이다.
"""

import errno
import importlib
import os
import socket
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from config.settings import base

_RAW = os.environ.get("E2E_DATA_DIR")
if not _RAW:
    raise ImproperlyConfigured("E2E_DATA_DIR 환경 변수에 임시 데이터 폴더를 적어야 합니다.")
_DATA = Path(_RAW).resolve()
if _DATA.is_relative_to((base.BASE_DIR / ".data").resolve()):
    raise ImproperlyConfigured("E2E 는 backend/.data/ 를 쓸 수 없습니다.")

# dev 설정은 가져오는 순간 backend/.data/ 에 비밀 키를 쓴다. 그 두 함수만 임시 폴더로 돌려 가져온다.
_database, _secret_key = base.database, base.secret_key
base.database = lambda _ignored: _database(_DATA)
base.secret_key = lambda _ignored: _secret_key(_DATA)
try:
    _dev = importlib.import_module("config.settings.dev")
finally:
    base.database, base.secret_key = _database, _secret_key

globals().update({name: value for name, value in vars(_dev).items() if name.isupper()})
DATA_DIR = _DATA
DATABASES = _database(_DATA)
SECRET_KEY = _secret_key(_DATA)

_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _blocked(address: object) -> bool:
    """주소 튜플이 루프백이 아니면 참. 유닉스 소켓 경로는 통과."""
    return isinstance(address, tuple) and address[0] not in _LOOPBACK


def _record(address: object) -> None:
    """막은 시도를 SF_NET_LOG 에 한 줄 덧붙인다 (sf gate e2e 검사 15)."""
    log = os.environ.get("SF_NET_LOG")
    if log and isinstance(address, tuple):
        with open(log, "a", encoding="utf-8") as out:
            out.write(f"server {address[0]}:{address[1]}\n")


def _guarded_connect(self: socket.socket, address: object) -> None:
    if _blocked(address):
        _record(address)
        raise OSError(errno.ENETUNREACH, f"E2E 는 바깥 연결을 막습니다: {address}")
    _real_connect(self, address)


def _guarded_connect_ex(self: socket.socket, address: object) -> int:
    if _blocked(address):
        _record(address)
        return errno.ENETUNREACH
    return _real_connect_ex(self, address)


socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex
