"""E2E 공용 fixture: 서버, 브라우저, 스크린샷 (공장 템플릿, T-23).

서버는 시나리오마다 tmp_path 의 새 데이터 폴더에서 띄우고 끝나면 그 프로세스만 멈춘다.
서버 프로세스에는 os.environ 을 그대로 물려준다. `sf gate e2e` 가 넣은 소켓 가드(PYTHONPATH)와
SF_NET_LOG 가 서버까지 따라가야 앱의 바깥 연결이 막히고 기록된다.
E2E_PACKAGE 에 빌드한 실행 파일을 적으면 개발 서버 대신 그것을 띄운다 (패키지 대상 E2E).
준비 데이터는 두 경우 모두 manage.py 로 넣는다. 스키마가 같아서 패키지도 그 데이터를 그대로 연다.
브라우저는 내려받지 않고 컴퓨터의 Chrome 을 쓴다. 127.0.0.1 밖 요청은 끊고, SF_NET_LOG 가 있으면
`browser <URL>` 한 줄을 적는다.

시나리오 테스트는 SC 마다 `test_scNN_<이름>.py` 로 이 폴더에 둔다. 준비 데이터 함수는
`seed_data.py` 에 둔다 (둘 다 프로젝트가 작성한다).
"""

import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import (
    Browser,
    BrowserContext,
    Dialog,
    Page,
    Response,
    Route,
    sync_playwright,
)

E2E_DIR = Path(__file__).resolve().parent
BACKEND_DIR = E2E_DIR.parent / "backend"
SHOT_DIR = E2E_DIR / "screenshots"
START_TIMEOUT_SECONDS = 90
COMMAND_TIMEOUT_SECONDS = 300
HOST_RULES = "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"
_RETRY_GAP = Event()  # 켜지지 않는 신호: 조건 확인 사이의 짧은 간격에만 쓴다
PACKAGE = os.environ.get("E2E_PACKAGE")
# 패키지는 %LOCALAPPDATA%\\{{project}}\\ 를 데이터 폴더로 쓴다 (config/settings/packaged.py).
PACKAGE_DIR_NAME = "{{project}}"
# 실행 창에 보이는 주소. 정규식 이스케이프를 손으로 쓰면 검사 15(정적)가 주소로 오인한다.
ADDRESS = re.compile(re.escape(b"http://127.0.0.1:") + rb"(\d+)/")
SCENARIO_FILE = re.compile(r"test_sc(\d+)")


def server_python() -> str:
    """Django 서버와 manage.py 를 돌릴 파이썬. E2E_SERVER_PYTHON, 없으면 backend 가상환경."""
    configured = os.environ.get("E2E_SERVER_PYTHON")
    if configured:
        return configured
    return str(BACKEND_DIR / ".venv" / "bin" / "python")


def record_blocked(line: str) -> None:
    """막은 바깥 연결 시도를 SF_NET_LOG 에 한 줄 덧붙인다 (sf gate e2e 검사 15)."""
    log = os.environ.get("SF_NET_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as out:
            out.write(f"{line}\n")


@dataclass
class Server:
    """띄운 개발 서버 하나."""

    data_dir: Path
    port: int
    process: subprocess.Popen[bytes]

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _tail(path: Path, lines: int = 40) -> str:
    return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])


def _server_env(data_dir: Path) -> dict[str, str]:
    """서버 환경: os.environ 전부(공장 가드·SF_NET_LOG 포함)와 E2E 설정. 물려받은 경로가 앞."""
    inherited = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    return {
        **os.environ,
        "E2E_DATA_DIR": str(data_dir),
        "DJANGO_SETTINGS_MODULE": "e2e_settings",
        "PYTHONPATH": os.pathsep.join([*inherited, str(E2E_DIR), str(BACKEND_DIR)]),
        "PYTHONUNBUFFERED": "1",
    }


class Workspace:
    """시나리오 하나가 쓰는 데이터 폴더들과 서버들."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._servers: list[Server] = []

    def _log(self, data_dir: Path) -> Path:
        return self.root / f"{data_dir.relative_to(self.root).parts[0]}.log"

    def _new_dir(self, name: str) -> Path:
        """시나리오 데이터 폴더. 패키지 모드에서는 <이름>/{{project}}/ 이다."""
        data_dir = self.root / name / PACKAGE_DIR_NAME if PACKAGE else self.root / name
        data_dir.mkdir(parents=True)
        return data_dir

    def _manage(self, data_dir: Path, *args: str) -> None:
        log = self._log(data_dir)
        with log.open("ab") as out:
            done = subprocess.run(
                [server_python(), str(BACKEND_DIR / "manage.py"), *args],
                cwd=BACKEND_DIR,
                env=_server_env(data_dir),
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=COMMAND_TIMEOUT_SECONDS,
                check=False,
            )
        if done.returncode != 0:
            raise RuntimeError(f"manage.py {args[0]} 실패 ({done.returncode})\n{_tail(log)}")

    def prepare(self, name: str, *seeds: str) -> Path:
        """새 데이터 폴더를 만들고 migrate 한 뒤 준비 데이터를 넣는다."""
        data_dir = self._new_dir(name)
        self._manage(data_dir, "migrate", "--noinput")
        for seed in seeds:
            self.seed(data_dir, seed)
        return data_dir

    def seed(self, data_dir: Path, function: str) -> None:
        """e2e/seed_data.py 의 함수를 manage.py shell 하위 프로세스로 부른다."""
        assert function.isidentifier()
        self._manage(data_dir, "shell", "-c", f"import seed_data; seed_data.{function}()")

    def clone(self, source: Path, name: str) -> Path:
        """서버가 떠 있지 않은 데이터 폴더의 DB 를 복사해 같은 처음 데이터로 시작한다."""
        data_dir = self._new_dir(name)
        shutil.copy2(source / "data.sqlite3", data_dir / "data.sqlite3")
        return data_dir

    def serve(self, data_dir: Path) -> Server:
        """서버를 띄우고 첫 화면이 200 으로 올 때까지 기다린다."""
        if PACKAGE:
            return self._serve_package(data_dir)
        port = _free_port()
        log = self._log(data_dir)
        manage = str(BACKEND_DIR / "manage.py")
        with log.open("ab") as out:
            process = subprocess.Popen(
                [server_python(), manage, "runserver", f"127.0.0.1:{port}", "--noreload"],
                cwd=BACKEND_DIR,
                env=_server_env(data_dir),
                stdout=out,
                stderr=subprocess.STDOUT,
            )
        server = Server(data_dir, port, process)
        self._servers.append(server)
        self._wait_ready(server, log)
        return server

    def _start_package(self, data_dir: Path, log: Path) -> subprocess.Popen[bytes]:
        # 런처의 webbrowser.open 이 아무 일도 하지 않는 명령을 부르게 한다.
        no_browser = f'"{Path(sys.executable).as_posix()}" -c pass %s'
        env = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
        env |= {"LOCALAPPDATA": str(data_dir.parent), "BROWSER": no_browser}
        with log.open("ab") as out:
            return subprocess.Popen(
                [str(PACKAGE)], env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out
            )

    def _serve_package(self, data_dir: Path) -> Server:
        """실행 파일을 띄우고 실행 창에 보인 주소로 접속한다. 브라우저는 열지 않는다."""
        log = self._log(data_dir)
        start = log.stat().st_size if log.exists() else 0
        process = self._start_package(data_dir, log)
        waited = 0.0
        while waited < START_TIMEOUT_SECONDS:
            found = ADDRESS.search(log.read_bytes()[start:])
            if found:
                server = Server(data_dir, int(found.group(1)), process)
                self._servers.append(server)
                self._wait_ready(server, log)
                return server
            if process.poll() is not None:
                raise RuntimeError(f"패키지가 바로 끝났습니다\n{_tail(log)}")
            _RETRY_GAP.wait(0.2)
            waited += 0.2
        process.kill()
        raise RuntimeError(
            f"패키지가 {START_TIMEOUT_SECONDS}초 안에 주소를 보이지 않았습니다\n{_tail(log)}"
        )

    def _wait_ready(self, server: Server, log: Path) -> None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        waited = 0.0
        while waited < START_TIMEOUT_SECONDS:
            if server.process.poll() is not None:
                raise RuntimeError(f"서버가 바로 끝났습니다\n{_tail(log)}")
            try:
                with opener.open(f"{server.base_url}/", timeout=3) as response:
                    if response.status == 200:
                        return
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                pass
            _RETRY_GAP.wait(0.2)
            waited += 0.2
        raise RuntimeError(
            f"서버가 {START_TIMEOUT_SECONDS}초 안에 응답하지 않았습니다\n{_tail(log)}"
        )

    def close(self) -> None:
        """이 작업공간이 띄운 서버 프로세스만 멈춘다."""
        for server in self._servers:
            server.process.terminate()
            try:
                server.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.process.kill()
                server.process.wait(timeout=15)


def save_screenshot(page: Page, scenario: str, label: str) -> Path:
    """e2e/screenshots/<SC 번호>/<단계 번호>-<이름>.png 를 남긴다. sf gate e2e 가 보관한다."""
    folder = SHOT_DIR / scenario
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{label}.png"
    page.screenshot(path=str(path))
    return path


class Session:
    """브라우저 맥락 하나(서버 하나를 쓰는 사람 하나)와 그 안에서 모은 문제 기록."""

    def __init__(self, context: BrowserContext, scenario: str) -> None:
        self.context = context
        self.scenario = scenario
        self.dialogs: list[str] = []
        self.external: list[str] = []
        self.problems: list[str] = []
        context.route("**/*", self._guard)
        self.page = self.open_page()

    def _guard(self, route: Route) -> None:
        """127.0.0.1 밖 요청은 끊고 기록한다. favicon 은 빈 응답."""
        parts = urlsplit(route.request.url)
        if parts.hostname != "127.0.0.1":
            self.external.append(route.request.url)
            record_blocked(f"browser {route.request.url}")
            route.abort()
        elif parts.path == "/favicon.ico":
            route.fulfill(status=204)
        else:
            route.continue_()

    def open_page(self) -> Page:
        """새 탭. 콘솔 오류·페이지 예외·5xx·확인 창을 지켜본다."""
        page = self.context.new_page()
        page.on("console", lambda message: self._console(message.type, message.text))
        page.on("pageerror", lambda error: self.problems.append(f"페이지 예외: {error}"))
        page.on("response", self._response)
        page.on("dialog", self._dialog)
        return page

    def _console(self, kind: str, text: str) -> None:
        if kind == "error":
            self.problems.append(f"콘솔 오류: {text}")

    def _response(self, response: Response) -> None:
        if response.status >= 500:
            self.problems.append(f"{response.status} 응답: {response.url}")

    def _dialog(self, dialog: Dialog) -> None:
        self.dialogs.append(dialog.message)
        dialog.accept()

    def shot(self, label: str, page: Page | None = None) -> None:
        """이 시나리오의 스크린샷 한 장."""
        save_screenshot(page or self.page, self.scenario, label)

    def assert_clean(self) -> None:
        """바깥 요청 0건, 콘솔 오류·페이지 예외·5xx 0건."""
        assert self.external == [], f"바깥 요청이 있었습니다: {self.external}"
        assert self.problems == [], f"브라우저 문제: {self.problems}"


def scenario_of(path: Path) -> str:
    """테스트 파일 이름 test_scNN_* 에서 SC-NN. 다른 이름이면 파일 이름 그대로."""
    found = SCENARIO_FILE.match(path.stem)
    return f"SC-{found.group(1)}" if found else path.stem


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    """컴퓨터의 Chrome. 127.0.0.1 밖 이름 풀이를 Chrome 인자로도 막는다."""
    headed = os.environ.get("E2E_HEADED") == "1"
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(
            channel="chrome", headless=not headed, args=[HOST_RULES]
        )
        yield chrome
        chrome.close()


@pytest.fixture
def servers(tmp_path: Path) -> Iterator[Workspace]:
    """시나리오마다 새 데이터 폴더(tmp_path)와 그 안에서 띄운 서버들."""
    workspace = Workspace(tmp_path)
    yield workspace
    workspace.close()


@pytest.fixture
def open_session(
    browser: Browser, request: pytest.FixtureRequest
) -> Iterator[Callable[[Server], Session]]:
    """서버 하나를 쓰는 브라우저 맥락을 연다. 맥락마다 쿠키가 따로다."""
    scenario = scenario_of(request.path)
    sessions: list[Session] = []

    def open_(server: Server) -> Session:
        context = browser.new_context(
            base_url=server.base_url,
            viewport={"width": 1280, "height": 720},
            accept_downloads=True,
            locale="ko-KR",
        )
        context.set_default_timeout(15_000)
        session = Session(context, scenario)
        sessions.append(session)
        return session

    yield open_
    for session in sessions:
        session.context.close()


@pytest.fixture
def screenshot(request: pytest.FixtureRequest) -> Callable[[Page, str], Path]:
    """screenshot(page, "01-목록") 으로 이 시나리오 폴더에 스크린샷을 남긴다."""
    scenario = scenario_of(request.path)
    return lambda page, label: save_screenshot(page, scenario, label)
