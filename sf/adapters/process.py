"""외부 명령 실행 (git·gh CLI 어댑터가 함께 쓴다, T-07)."""

from __future__ import annotations

# 셸 없이 고정된 실행 파일만 부른다(인자는 리스트). 그래서 B404·B603 경고를 끈다.
import subprocess  # nosec B404
from collections.abc import Callable
from pathlib import Path

Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]
# 작업 폴더와 시간 제한(초, None 이면 무제한)을 받는 실행기 (T-14 sf run).
FolderRunner = Callable[[list[str], Path, float | None], subprocess.CompletedProcess[str]]


def run_command(args: list[str]) -> subprocess.CompletedProcess[str]:
    """셸 없이 명령을 실행하고 출력을 문자열로 모은다. 종료 코드 판단은 호출한 쪽이 한다."""
    return subprocess.run(args, capture_output=True, text=True, check=False)  # nosec B603


def run_in(
    args: list[str], cwd: Path, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """cwd 에서 셸 없이 실행한다. 시간 제한을 넘으면 subprocess.TimeoutExpired.

    표준 입력은 비운다(DEVNULL). 백그라운드에서 돌 때 물려받은 stdin 이 닫혀 있으면
    OpenCode(Bun) 하위 프로세스가 fd 0 오류로 죽는다 (T-21 시범 실행에서 확인).
    """
    return subprocess.run(  # nosec B603
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
