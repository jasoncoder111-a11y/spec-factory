"""T-04 시험 앱 실행기 (F-15 동작 순서를 흉내 낸다).

마이그레이션 적용 → 127.0.0.1 빈 포트 고르기 → waitress 시작 → 기본 브라우저 열기.
"""

import argparse
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

APP_DIR_NAME = "sf-pilot-hello"
DEFAULT_PORT = 8000


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def free_port(preferred: int) -> int:
    """기본 포트가 쓰이고 있으면 운영체제가 주는 빈 포트를 고른다."""
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return int(sock.getsockname()[1])
    raise RuntimeError("빈 포트를 찾지 못했습니다")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="T-04 시험 앱")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="브라우저를 열지 않는다")
    parser.add_argument("--port-file", type=Path, help="고른 포트를 이 파일에 쓴다")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hello.settings")
    os.environ["HELLO_DB"] = str(data_dir() / "db.sqlite3")

    import django
    from django.core.management import call_command

    django.setup()
    call_command("migrate", interactive=False, verbosity=0)

    from hello.wsgi import application
    from waitress import serve

    port = free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"데이터 폴더: {data_dir()}", flush=True)
    print(f"주소: {url} (끝내려면 이 창을 닫으세요)", flush=True)
    if args.port_file:
        args.port_file.write_text(str(port), encoding="ascii")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    serve(application, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
