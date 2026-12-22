"""배포 앱의 시작점 (T-27, 아키텍처 §9.1). 관련: FR-08, US-08, API-C01, API-C03, BR-24, AC-15.3.

데이터 확인 → 잠금 → 백업 → 마이그레이션 → 앱 정보 기록 → waitress(127.0.0.1) → 브라우저 열기.
업무 규칙은 없다. 창에 보이는 앱 이름은 설정 APP_NAME 에서 읽는다.
Django 를 쓰는 import 는 설정 이름을 정한 뒤에 해야 해서 함수 안에 둔다.

같은 데이터 폴더로 이미 실행 중이면 새로 열지 않고 기존 주소를 연다 (A10-04, BR-24).
데이터 폴더의 app.lock 잠금이 판단하고, app.url 은 주소를 건네기만 한다.

네트워크 가드: 환경 변수 APP_NET_GUARD=1 일 때만(build.ps1 의 패키지 실행 시험) 127.0.0.1·::1·
localhost 밖으로의 연결과 외부 이름 풀이를 OSError 로 막고 SF_NET_LOG 에 `server <대상>` 을 적는다.
공장 `sf gate e2e` 의 가드와 같은 동작이고 표준 라이브러리만 쓴다. 평소 실행에는 영향이 없다.
"""

import contextlib
import errno
import ipaddress
import logging
import os
import socket
import sqlite3
import sys
import time
import webbrowser
from pathlib import Path
from typing import IO, Any

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

DEFAULT_PORT = 8765
RUNNING = "{name}{particle} 실행 중입니다. 이 창을 닫으면 종료됩니다."
NOT_STARTED = "앱을 시작하지 못했습니다. 이 창의 내용을 담당자에게 알리세요."
ALREADY_RUNNING = "이미 실행 중입니다. 열려 있는 창의 주소를 엽니다: {url}"
ALREADY_STARTING = "이미 시작하는 중입니다. 잠시 뒤 열리는 브라우저 창을 쓰세요."
URL_WAIT_SECONDS = 10.0
# 잠금 파일은 프로세스가 끝날 때까지 열어 둔다. 끝나거나 죽으면 OS 가 잠금을 푼다.
_held: list[IO[str]] = []


NET_GUARD_ENV = "APP_NET_GUARD"
NET_LOG_ENV = "SF_NET_LOG"
_LOCAL_NAMES = frozenset({"localhost", "localhost.", "ip6-localhost", "ip6-loopback"})


def _is_loopback(host: str) -> bool:
    if host.lower() in _LOCAL_NAMES:
        return True
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return bool(address.is_loopback or (mapped is not None and mapped.is_loopback))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


def _record_blocked(target: str) -> None:
    """막은 시도를 SF_NET_LOG 에 한 줄 적는다. 변수가 없으면 적지 않는다."""
    path = os.environ.get(NET_LOG_ENV)
    if not path:
        return
    with contextlib.suppress(OSError), open(path, "a", encoding="utf-8") as log:
        log.write(f"server {target}\n")


def _outside(address: object) -> str | None:
    """막을 주소면 기록할 대상 문자열. 루프백·유닉스 소켓 경로는 None."""
    if not isinstance(address, tuple) or len(address) < 2:
        return None
    host = str(address[0])
    if _is_loopback(host):
        return None
    return f"[{host}]:{address[1]}" if ":" in host else f"{host}:{address[1]}"


def _name_allowed(host: object) -> bool:
    """이름 풀이 허용: 비어 있음(바인드용)·IP 글자·localhost."""
    if host is None:
        return True
    text = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
    return not text or _is_ip(text) or _is_loopback(text)


def install_net_guard() -> bool:
    """APP_NET_GUARD=1 이면 socket 을 감싸 밖으로의 연결을 막는다. 감쌌으면 True."""
    if os.environ.get(NET_GUARD_ENV) != "1":
        return False
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo
    real_create_connection = socket.create_connection

    def connect(self: socket.socket, address: Any) -> None:
        target = _outside(address)
        if target is not None:
            _record_blocked(target)
            raise OSError(errno.ENETUNREACH, f"외부 연결을 막았습니다: {target}")
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        target = _outside(address)
        if target is not None:
            _record_blocked(target)
            return errno.ENETUNREACH
        return real_connect_ex(self, address)

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if not _name_allowed(host):
            text = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
            _record_blocked(f"{text}:{port}")
            raise socket.gaierror(socket.EAI_NONAME, f"외부 이름 풀이를 막았습니다: {text}")
        return real_getaddrinfo(host, port, *args, **kwargs)

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        target = _outside(address)
        if target is not None:
            _record_blocked(target)
            raise OSError(errno.ENETUNREACH, f"외부 연결을 막았습니다: {target}")
        return real_create_connection(address, *args, **kwargs)

    socket.socket.connect = connect  # type: ignore[method-assign,assignment]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign,assignment]
    socket.getaddrinfo = getaddrinfo
    socket.create_connection = create_connection
    return True


def _subject(name: str) -> str:
    """앱 이름 뒤의 주격 조사: 받침이 있는 한글로 끝나면 '이', 아니면 '가'."""
    last = name[-1:] or "가"
    if "가" <= last <= "힣" and (ord(last) - ord("가")) % 28:
        return "이"
    return "가"


class StartRefused(Exception):
    """앱을 열지 않는 까닭. 메시지는 실행 창에 그대로 보인다."""


def _restore(backup: Path, database: Path) -> None:
    """백업 파일의 내용을 지금 DB 에 덮어쓴다."""
    with (
        contextlib.closing(sqlite3.connect(backup)) as source,
        contextlib.closing(sqlite3.connect(database)) as target,
    ):
        source.backup(target)


def _upgrade() -> None:
    """적용할 마이그레이션이 있으면 백업한 뒤 적용한다. 실패하면 백업으로 되돌린다.

    더 새 버전이 만든 데이터는 열지 않는다. 백업 표가 아직 없으면 첫 실행이라 백업할 것이 없다.
    """
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from django.utils import timezone

    from apps.core.domain import BackupFailed
    from apps.core.models import Backup
    from apps.core.services import create_backup

    executor = MigrationExecutor(connection)
    loader = executor.loader
    if set(loader.applied_migrations) - set(loader.disk_migrations):
        raise StartRefused("데이터가 더 새 버전의 앱에서 만들어졌습니다. 새 버전 앱으로 여세요.")
    if not executor.migration_plan(loader.graph.leaf_nodes()):
        return
    before = None
    if Backup._meta.db_table in connection.introspection.table_names():
        try:
            before = create_backup(
                Backup.Reason.MIGRATION, settings.DATA_DIR, settings.APP_VERSION, timezone.now()
            )
        except BackupFailed as error:
            raise StartRefused(str(error)) from error
    try:
        call_command("migrate", interactive=False, verbosity=0)
    except Exception as error:
        if before is None:
            raise
        logging.getLogger(__name__).exception("마이그레이션 실패")
        connection.close()
        path = settings.DATA_DIR / "backups" / before.file_name
        try:
            _restore(path, settings.DATA_DIR / "data.sqlite3")
        except (OSError, sqlite3.Error) as second:
            raise StartRefused(
                "새 버전으로 바꾸다 실패했고 이전 상태로도 돌아오지 못했습니다. "
                f"앱을 다시 열지 말고 백업 파일을 보관한 뒤 담당자에게 알리세요: {path}"
            ) from second
        raise StartRefused(
            "새 버전으로 바꾸다 실패해 이전 상태로 되돌렸습니다. 이전 버전 앱을 쓰고 "
            f"담당자에게 알리세요. 백업 파일: {path}"
        ) from error
    connection.close()


def _record_app_info() -> None:
    """마이그레이션 직후 앱 정보를 이 실행에 맞춰 한 번 기록한다 (G2-01 A06-04, API-C01).

    적용할 마이그레이션이 없어도(버전만 바뀐 경우) 기록한다. 화면·API 는 읽기만 한다.
    """
    from django.db import connection

    from apps.core.startup import record_app_info

    record_app_info()
    connection.close()


def _lock(data_dir: Path) -> bool:
    """데이터 폴더의 잠금을 기다리지 않고 잡는다. 다른 실행이 잡고 있으면 False."""
    handle = (data_dir / "app.lock").open("a+")
    try:
        if sys.platform == "win32":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _held.append(handle)
    # 강제로 죽은 실행이 남긴 주소는 쓰지 않는다.
    (data_dir / "app.url").unlink(missing_ok=True)
    return True


def _running_url(data_dir: Path) -> str:
    """먼저 실행된 쪽이 남긴 주소. 아직 시작 중이면 잠시 기다리고, 끝내 없으면 빈 문자열."""
    path = data_dir / "app.url"
    deadline = time.monotonic() + URL_WAIT_SECONDS
    while True:
        with contextlib.suppress(OSError):
            url = path.read_text(encoding="utf-8").strip()
            if url:
                return url
        if time.monotonic() >= deadline:
            return ""
        time.sleep(0.2)


def _open_running(data_dir: Path) -> int:
    """이미 떠 있는 실행의 주소를 브라우저로 연다. 서버·백업·마이그레이션은 하지 않는다."""
    url = _running_url(data_dir)
    if not url:
        print(ALREADY_STARTING, flush=True)
        return 0
    print(ALREADY_RUNNING.format(url=url), flush=True)
    webbrowser.open(url)
    return 0


def _publish(data_dir: Path, url: str) -> Path:
    """두 번째 실행이 읽을 주소를 남긴다. 반쯤 쓴 파일을 읽지 않게 바꿔 끼운다."""
    path = data_dir / "app.url"
    temp = data_dir / "app.url.tmp"
    temp.write_text(url, encoding="utf-8")
    os.replace(temp, path)
    return path


def _listen() -> socket.socket:
    """127.0.0.1 의 기본 포트를 잡는다. 쓰이고 있으면 빈 포트를 잡는다 (BR-24)."""
    for port in (DEFAULT_PORT, 0):
        sock = socket.socket()
        # 윈도의 SO_REUSEADDR 은 남이 쓰는 포트도 잡게 하므로 반대 뜻의 옵션을 쓴다.
        option = getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR)
        sock.setsockopt(socket.SOL_SOCKET, option, 1)
        try:
            sock.bind(("127.0.0.1", port))
            # 다른 프로그램이 bind 만 했는지 listen 까지 했는지와 상관없이 여기서 확정한다.
            sock.listen()
        except OSError:
            sock.close()
            if port == 0:
                raise
            continue
        return sock
    raise AssertionError("빈 포트를 잡거나 예외가 난다")


def _serve(data_dir: Path) -> None:
    """서버를 열고 브라우저를 띄운 뒤 창이 닫힐 때까지 요청을 받는다."""
    from django.conf import settings
    from waitress import create_server

    from config.wsgi import application

    running = RUNNING.format(name=settings.APP_NAME, particle=_subject(settings.APP_NAME))

    sock = _listen()
    server = create_server(application, sockets=[sock])
    url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
    published = _publish(data_dir, url)
    try:
        # 브라우저가 열리지 않으면 이 주소를 직접 연다.
        print(running, f"주소: {url}", sep="\n", flush=True)
        webbrowser.open(url)
        server.run()
    finally:
        published.unlink(missing_ok=True)


def _refuse(message: str) -> int:
    """까닭을 보이고 창이 바로 닫히지 않게 기다린다."""
    print(message, flush=True)
    if sys.stdin and sys.stdin.isatty():
        with contextlib.suppress(EOFError, KeyboardInterrupt):
            input("Enter 키를 누르면 닫힙니다.")
    return 1


def main() -> int:
    """배포 설정으로 앱을 연다. 열지 못하면 까닭을 보이고 1 을 준다.

    같은 데이터 폴더로 이미 실행 중이면 기존 주소만 열고 0 을 준다 (A10-04, BR-24).
    네트워크 가드는 Django 를 읽기 전에 켠다 (APP_NET_GUARD=1 일 때만).
    """
    install_net_guard()
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.packaged"
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    try:
        import django
        from django.conf import settings

        django.setup()
        if not _lock(settings.DATA_DIR):
            return _open_running(settings.DATA_DIR)
        _upgrade()
        _record_app_info()
        _serve(settings.DATA_DIR)
    except StartRefused as error:
        return _refuse(str(error))
    except Exception as error:
        logging.getLogger(__name__).exception("시작 실패")
        return _refuse(f"{NOT_STARTED}\n{type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
