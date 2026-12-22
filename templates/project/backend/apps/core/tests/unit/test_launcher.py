"""배포 런처 시험 (T-27, 아키텍처 §4). 시범 test_t14_launcher.py 를 업무 없이 일반화했다.

관련: T-27, FR-08, US-08, API-C01, API-C03, BR-24, AC-15.2, AC-15.3.

위치 결정: 런처는 업무 앱이 아니라 공통 틀(apps/core)과 packaging/launcher.py 에만 기대므로 시험도
apps/core/tests/unit 에 둔다. 새 프로젝트를 찍으면 이 시험도 함께 복사되어 그 프로젝트의 pytest 에서
돈다 (공장 시험 tests/test_t27_launcher_template.py 가 찍어서 돌려 본다).

구현이 맞춰야 할 인터페이스 (packaging/launcher.py)
  main() -> int                 시작점. 시작하자마자 install_net_guard() 를 부른다.
  install_net_guard() -> bool   환경 변수 APP_NET_GUARD=1 일 때만 socket 의 connect·connect_ex·
                                create_connection·getaddrinfo 를 감싸 127.0.0.1·::1·localhost 밖을
                                OSError 로 막고 SF_NET_LOG 파일에 `server <대상>` 한 줄을 덧붙인다.
                                감쌌으면 True, 아니면 아무것도 바꾸지 않고 False.
  waitress 는 서버를 여는 함수 안에서 불러온다 (모듈을 불러오거나 시작 거부 경로에서는 필요 없다).
  창 출력: 실행 중 안내 한 줄 뒤에 `주소: http://127.0.0.1:<포트>/`. 거부 때 종료 코드 1, 글에
  "이전 상태로 되돌렸습니다"(마이그레이션 실패), "더 새 버전", "시작하지 못했습니다".

waitress 가 없는 환경(공장 가상환경)에서는 서버를 여는 시험만 건너뛴다.
"""

import contextlib
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from unittest import TestCase, skipUnless

BACKEND = Path(__file__).resolve().parents[4]
LAUNCHER = BACKEND.parent / "packaging" / "launcher.py"
HAS_WAITRESS = importlib.util.find_spec("waitress") is not None
NEEDS_SERVER = skipUnless(HAS_WAITRESS, "waitress 가 없어 서버를 열 수 없다")
# 템플릿에는 첫 화면("/")이 없다(업무 앱이 더한다). 서버가 응답하는지는 앱 정보 API 로 본다.
INFO = "api/v1/core/info"
# 브라우저를 여는 대신 주소를 표준 오류로 알린다.
WRAPPER = """
import runpy, sys, webbrowser
webbrowser.open = lambda url, *a, **k: print("OPEN", url, file=sys.stderr, flush=True)
runpy.run_path(sys.argv[1], run_name="__main__")
"""
# 가드 시험: 런처를 불러와 가드만 켜 보고, 지어낸 문서용 주소(203.0.113.9)로 연결을 시도한다.
GUARD_SCRIPT = """
import importlib.util, json, socket, sys
spec = importlib.util.spec_from_file_location("launcher", sys.argv[1])
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
before = (socket.socket.connect, socket.create_connection, socket.getaddrinfo)
installed = launcher.install_net_guard()
changed = before != (socket.socket.connect, socket.create_connection, socket.getaddrinfo)
result = {"installed": installed, "changed": changed}
server = socket.socket()
server.bind(("127.0.0.1", 0))
server.listen()
try:
    socket.create_connection(("127.0.0.1", server.getsockname()[1]), timeout=2).close()
    result["loopback"] = "ok"
except OSError as exc:
    result["loopback"] = repr(exc)
attempts = {
    "connect": lambda: socket.create_connection(("203.0.113.9", 80), timeout=1),
    "name": lambda: socket.getaddrinfo("example.invalid", 80),
}
for key, call in (attempts.items() if installed else []):
    try:
        call()
        result[key] = "reached"
    except OSError:
        result[key] = "blocked"
    except Exception as exc:
        result[key] = repr(exc)
print(json.dumps(result))
"""


class LauncherCase(TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="t27-")))
        self.root = root
        self.env = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
        self.env |= {
            "LOCALAPPDATA": str(root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONIOENCODING": "utf-8",
        }
        for name in ("APP_NET_GUARD", "SF_NET_LOG"):
            self.env.pop(name, None)
        self.window = ""

    @property
    def data_dir(self) -> Path:
        return self.root / "{{project}}"

    def process(self) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [sys.executable, "-c", WRAPPER, str(LAUNCHER)],
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )

    @contextlib.contextmanager
    def running(self) -> Iterator[str]:
        """런처를 띄우고 연 주소를 준다. 끝나면 창에 보인 글을 self.window 에 남긴다."""
        proc = self.process()
        timer = threading.Timer(30, proc.kill)
        timer.start()
        try:
            assert proc.stderr is not None
            lines: list[str] = []
            for line in proc.stderr:
                lines.append(line)
                if line.startswith("OPEN "):
                    break
            self.assertTrue(lines and lines[-1].startswith("OPEN "), "".join(lines))
            yield lines[-1].split()[1]
        finally:
            timer.cancel()
            proc.terminate()
            self.window = proc.communicate(timeout=10)[0]

    def refused(self) -> str:
        """시작하지 못하고 끝난 런처가 창에 보인 글."""
        proc = self.process()
        try:
            out, err = proc.communicate(timeout=30)
        finally:
            proc.kill()
        self.assertEqual(proc.returncode, 1, err)
        self.assertNotIn("OPEN", err)
        self.assertNotIn("Traceback", out)
        return out

    def get(self, url: str) -> str:
        with urllib.request.urlopen(url, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            return str(resp.read().decode())

    def manage(self, *args: str) -> None:
        env = {**self.env, "DJANGO_SETTINGS_MODULE": "config.settings.packaged"}
        command = [sys.executable, "manage.py", *args]
        subprocess.run(command, cwd=BACKEND, env=env, check=True, capture_output=True)

    def sql(self, query: str) -> list[tuple[object, ...]]:
        with contextlib.closing(sqlite3.connect(self.data_dir / "data.sqlite3")) as conn, conn:
            return conn.execute(query).fetchall()

    def applied(self) -> set[tuple[object, ...]]:
        return set(self.sql("SELECT app, name FROM django_migrations"))

    def backup_files(self) -> list[str]:
        return sorted(p.name for p in (self.data_dir / "backups").glob("*"))


@NEEDS_SERVER
class StartTests(LauncherCase):
    def test_first_run_serves_the_app_on_loopback(self) -> None:
        """T-27, API-C01: 빈 폴더에서 시작해 정적 파일·앱 정보를 내려주고 백업은 없다."""
        with self.running() as url:
            # 정규식 이스케이프를 손으로 쓰면 외부 주소 정적 검사가 주소로 오인한다.
            self.assertRegex(url, "^" + re.escape("http://127.0.0.1:") + r"\d+/$")
            self.get(url + "static/vendor/htmx/htmx.min.js")
            info = json.loads(self.get(url + INFO))
        self.assertEqual(info["app_version"], "0.1.0")
        self.assertTrue((self.data_dir / "data.sqlite3").is_file())
        self.assertEqual(self.backup_files(), [])
        # 브라우저가 안 열려도 주소를 보고 연다 (패키지 E2E 도 이 줄로 주소를 찾는다).
        self.assertIn(f"주소: {url}", self.window.split("\n"))

    def test_second_run_keeps_data_without_a_backup(self) -> None:
        """T-27: 다시 실행해도 데이터가 남고, 적용할 마이그레이션이 없으면 백업하지 않는다."""
        with self.running():
            pass
        self.sql("CREATE TABLE keep_marker (note TEXT)")
        self.sql("INSERT INTO keep_marker VALUES ('남는 값')")
        before = self.applied()
        with self.running() as url:
            self.get(url + INFO)
        self.assertEqual(self.applied(), before)
        self.assertEqual(self.sql("SELECT note FROM keep_marker"), [("남는 값",)])
        self.assertEqual(self.backup_files(), [])

    def test_pending_migration_is_applied_after_a_backup(self) -> None:
        """T-27, FR-08, API-C03: 업그레이드 전 상태가 백업 목록에 남는다."""
        self.manage("migrate", "--noinput")
        full = self.applied()
        self.manage("migrate", "auth", "0011", "--noinput")
        old = self.applied()
        self.assertLess(old, full)
        with self.running() as url:
            listed = json.loads(self.get(url + "api/v1/core/backups"))
        self.assertEqual(self.applied(), full)
        self.assertEqual(self.sql("SELECT reason FROM core_backup"), [("migration",)])
        self.assertIn("migration", json.dumps(listed))
        files = self.backup_files()
        self.assertEqual(len(files), 1)
        with contextlib.closing(sqlite3.connect(self.data_dir / "backups" / files[0])) as conn:
            kept = set(conn.execute("SELECT app, name FROM django_migrations").fetchall())
        self.assertEqual(kept, old)


class RefusalTests(LauncherCase):
    def test_failed_migration_returns_to_the_state_before(self) -> None:
        """T-27: 마이그레이션이 중간에 실패하면 백업으로 되돌리고 서버를 열지 않는다."""
        self.manage("migrate", "--noinput")
        self.manage("migrate", "auth", "0011", "--noinput")
        # 표는 있는데 기록이 없으면 "이미 있는 표" 로 실패한다.
        self.sql("DELETE FROM django_migrations WHERE app = 'core'")
        before = self.applied()
        out = self.refused()
        self.assertEqual(self.applied(), before)
        self.assertEqual(len(self.backup_files()), 1)
        self.assertIn("이전 상태로 되돌렸습니다", out)
        self.assertIn(self.backup_files()[0], out)

    def test_data_of_a_newer_version_is_not_opened(self) -> None:
        """T-27, 아키텍처 §4: 더 낮은 버전으로는 같은 데이터 폴더를 열지 않는다."""
        self.manage("migrate", "--noinput")
        self.sql(
            "INSERT INTO django_migrations (app, name, applied) "
            "VALUES ('core', '9999_future', '2027-01-01')"
        )
        before = self.applied()
        self.assertIn("더 새 버전", self.refused())
        self.assertEqual(self.applied(), before)
        self.assertEqual(self.backup_files(), [])

    def test_damaged_database_shows_a_message(self) -> None:
        """T-27: 데이터 파일이 깨져 있으면 원문 오류 대신 안내를 보이고 파일을 건드리지 않는다."""
        self.data_dir.mkdir()
        path = self.data_dir / "data.sqlite3"
        path.write_bytes(b"broken" * 400)
        self.assertIn("시작하지 못했습니다", self.refused())
        self.assertEqual(path.read_bytes(), b"broken" * 400)


@NEEDS_SERVER
class SingleInstanceTests(LauncherCase):
    def test_second_launch_opens_the_first_address_and_exits(self) -> None:
        """T-27, A10-04, BR-24: 실행 중에 다시 열면 서버·백업 없이 첫 주소만 열고 0 으로 끝난다."""
        with self.running() as url:
            proc = self.process()
            out, err = proc.communicate(timeout=20)
            self.assertEqual(proc.returncode, 0, f"{out}{err}")
            self.assertIn(f"OPEN {url}", err.splitlines())
            self.assertNotIn("Traceback", err)
            self.assertEqual(self.backup_files(), [])

    def test_launch_after_the_first_ended_serves_again(self) -> None:
        """T-27, BR-24: 첫 실행이 끝난 뒤(남은 주소 파일 포함)에는 다시 정상 시작한다."""
        with self.running() as first:
            self.get(first + INFO)
        with self.running() as url:
            self.get(url + INFO)
        self.assertIn(f"주소: {url}", self.window)


class NetGuardTests(LauncherCase):
    def guard(self, **env: str) -> dict[str, object]:
        done = subprocess.run(
            [sys.executable, "-c", GUARD_SCRIPT, str(LAUNCHER)],
            env={**self.env, **env},
            capture_output=True,
            encoding="utf-8",
            timeout=60,
            check=True,
        )
        return dict(json.loads(done.stdout.strip().splitlines()[-1]))

    def test_guard_on_blocks_outside_connections_and_logs_them(self) -> None:
        """T-27, AC-15.3: APP_NET_GUARD=1 이면 밖으로의 연결·이름 풀이가 OSError, 기록이 남는다."""
        log = self.root / "net-blocked.log"
        result = self.guard(APP_NET_GUARD="1", SF_NET_LOG=str(log))
        self.assertEqual(
            result,
            {
                "installed": True,
                "changed": True,
                "loopback": "ok",
                "connect": "blocked",
                "name": "blocked",
            },
        )
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertIn("server 203.0.113.9:80", lines)
        self.assertTrue(all(line.startswith("server ") for line in lines))

    def test_guard_off_leaves_sockets_untouched(self) -> None:
        """T-27: 가드를 켜지 않으면 socket 을 손대지 않고 기록 파일도 만들지 않는다."""
        log = self.root / "net-blocked.log"
        result = self.guard(SF_NET_LOG=str(log))
        self.assertIs(result["installed"], False)
        self.assertIs(result["changed"], False)
        self.assertEqual(result["loopback"], "ok")
        self.assertFalse(log.exists())

    def test_guard_value_other_than_one_is_off(self) -> None:
        """T-27: APP_NET_GUARD 가 1 이 아니면(예: 0) 켜지 않는다."""
        result = self.guard(APP_NET_GUARD="0")
        self.assertIs(result["installed"], False)
        self.assertIs(result["changed"], False)
