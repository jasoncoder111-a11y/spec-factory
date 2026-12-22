"""외부 명령 실행 (git·gh CLI 어댑터가 함께 쓴다, T-07)."""

from __future__ import annotations

import contextlib
import os
import signal

# 셸 없이 고정된 실행 파일만 부른다(인자는 리스트). 그래서 B404·B603 경고를 끈다.
import subprocess  # nosec B404
import time
from collections.abc import Callable, Mapping
from pathlib import Path

# 한 명령이 함께 띄울 수 있는 프로세스 수. 관문의 pytest 와 OpenCode 는 보통 열 개가 안 된다.
MAX_PROCESSES = 64
_POLL_SECONDS = 1.0
_KILL_ROUNDS = 20

Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]
# 작업 폴더와 시간 제한(초, None 이면 무제한)을 받는 실행기 (T-14 sf run).
FolderRunner = Callable[[list[str], Path, float | None], subprocess.CompletedProcess[str]]


def run_command(args: list[str]) -> subprocess.CompletedProcess[str]:
    """셸 없이 명령을 실행하고 출력을 문자열로 모은다. 종료 코드 판단은 호출한 쪽이 한다."""
    return subprocess.run(args, capture_output=True, text=True, check=False)  # nosec B603


class ProcessLimitExceeded(Exception):
    """띄운 명령의 하위 프로세스가 상한을 넘어 모두 멈췄다 (T-22)."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"하위 프로세스가 상한 {limit}개를 넘어 멈췄습니다")
        self.limit = limit


class _ProcessTree:
    """명령 하나와 그 자손. 다시 쓰인 PID 를 건드리지 않게 (PID, 시작 시각)으로 기억한다.

    자손은 부모가 먼저 끝나면 부모를 잃고, 세션을 새로 열면 프로세스 그룹도 달라진다.
    그래서 볼 때마다 새로 생긴 자손을 더해 둔다.
    """

    def __init__(self, root: int) -> None:
        self._root = root
        self._known: set[tuple[int, str]] = set()

    def alive(self) -> list[int]:
        listed = subprocess.run(  # nosec B603 B607
            ["ps", "-axo", "pid=,ppid=,pgid=,stat=,lstart="],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        rows = [line.split(None, 4) for line in listed.stdout.splitlines()]
        live = {
            int(pid): (int(parent), int(group), started)
            for pid, parent, group, stat, started in (row for row in rows if len(row) == 5)
            if not stat.startswith("Z")
        }
        family = {pid for pid, row in live.items() if (pid, row[2]) in self._known}
        family |= {pid for pid, row in live.items() if self._root in (pid, row[1])}
        while more := {p for p, row in live.items() if row[0] in family} - family:
            family |= more
        self._known |= {(pid, live[pid][2]) for pid in family}
        return sorted(family)

    def kill(self) -> None:
        """남은 자손이 없을 때까지 멈춘다. 멈추는 사이 새로 생긴 것도 다시 본다."""
        for _ in range(_KILL_ROUNDS):
            pids = self.alive()
            if not pids:
                return
            for pid in pids:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, signal.SIGKILL)
            time.sleep(0.05)


def run_in(
    args: list[str],
    cwd: Path,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    max_processes: int = MAX_PROCESSES,
) -> subprocess.CompletedProcess[str]:
    """cwd 에서 셸 없이 실행한다. 시간 제한을 넘으면 subprocess.TimeoutExpired.

    표준 입력은 비운다(DEVNULL). 백그라운드에서 돌 때 물려받은 stdin 이 닫혀 있으면
    OpenCode(Bun) 하위 프로세스가 fd 0 오류로 죽는다 (T-21 시범 실행에서 확인).
    하위 프로세스가 max_processes 개를 넘으면 ProcessLimitExceeded. 자기를 다시 부르는 테스트가
    300개를 넘겨 디스크를 채운 일이 있었다 (8-plan §8.1). 제한을 넘거나 중단되면 자손까지 멈춘다.
    시간 초과 예외의 output·stderr 에는 멈출 때까지 모인 출력이 담긴다 (T-22).
    """
    process = subprocess.Popen(  # nosec B603
        args,
        cwd=cwd,
        env=None if env is None else dict(env),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    tree = _ProcessTree(process.pid)
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        while True:
            left = _POLL_SECONDS if deadline is None else deadline - time.monotonic()
            try:
                out, err = process.communicate(timeout=max(0.0, min(_POLL_SECONDS, left)))
                return subprocess.CompletedProcess(args, process.returncode, out, err)
            except subprocess.TimeoutExpired:
                if deadline is not None and time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(args, timeout or 0.0) from None
            if len(tree.alive()) > max_processes:
                raise ProcessLimitExceeded(max_processes)
    except BaseException as exc:  # Ctrl+C 도 새 세션의 자손에게는 가지 않아 여기서 멈춘다
        tree.kill()
        out, err = process.communicate()
        if isinstance(exc, subprocess.TimeoutExpired):
            # T-22: 시간 초과 때도 그때까지 모인 출력을 넘긴다 (시범 실행에서 출력이 사라졌다)
            raise subprocess.TimeoutExpired(args, timeout or 0.0, out, err) from None
        raise
