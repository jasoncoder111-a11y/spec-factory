"""OpenCode 어댑터: CodingAgent 구현 (T-14, F-06, AC-06.3, 아키텍처 §7.1 agent).

역할(test·implement)마다 `opencode run` 을 따로 한 번씩 부른다.
모델 서버는 localhost 만 쓰고(NFR-03),
실행 앞뒤로 살아 있는지 확인해 죽었으면 ModelServerDown 을 낸다(재시도 횟수에 넣지 않음, AC-07.1).
시간 초과 때도 그때까지의 출력을 transcript 에 남긴다. 시범 실행에서 "시간 초과" 한 줄만 남아
무엇을 하다 멈췄는지 알 수 없었다 (T-22).
"""

from __future__ import annotations

import subprocess  # nosec B404
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from sf.adapters.process import FolderRunner, ProcessLimitExceeded, run_in
from sf.production.ports import AgentRun, ModelServerDown

AGENT_TIMEOUT = 3600.0
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_SUMMARY_WIDTH = 80

Probe = Callable[[str], bool]


def server_alive(base_url: str) -> bool:
    """GET <base>/v1/models 가 200 이면 산 것으로 본다 (llama.cpp·Ollama·MLX 공통)."""
    try:
        with urllib.request.urlopen(f"{base_url}/v1/models", timeout=5) as reply:  # nosec B310
            return int(reply.status) == 200
    except (OSError, urllib.error.URLError):
        return False


def _summary(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[-1][:_SUMMARY_WIDTH] if lines else ""


def _text(data: str | bytes | None) -> str:
    """시간 초과 예외에 담긴 출력 (T-22). bytes 는 utf-8 로 풀고 깨진 바이트는 바꾼다."""
    if data is None:
        return ""
    return data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data


class OpenCodeAgent:
    """프로젝트 폴더에서 opencode run --model <provider/model> 을 부른다."""

    def __init__(
        self,
        root: Path,
        model: str,
        server_url: str,
        runner: FolderRunner = run_in,
        probe: Probe = server_alive,
    ) -> None:
        if urlsplit(server_url).hostname not in _LOOPBACK_HOSTS:
            raise ValueError(f"모델 서버는 localhost 주소만 쓴다 (NFR-03): {server_url}")
        self._root = root
        self._model = model
        self._url = server_url.rstrip("/")
        self._run = runner
        self._alive = probe

    def _ensure_alive(self) -> None:
        if not self._alive(self._url):
            raise ModelServerDown(f"모델 서버가 응답하지 않습니다: {self._url}")

    def run(self, role: str, prompt: str, transcript: Path) -> AgentRun:
        self._ensure_alive()
        args = ["opencode", "run", "--model", self._model, "--title", f"sf {role}", prompt]
        transcript.parent.mkdir(parents=True, exist_ok=True)
        try:
            result = self._run(args, self._root, AGENT_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            lines = [_text(exc.output), _text(exc.stderr), f"시간 초과 ({AGENT_TIMEOUT:.0f}초)"]
            body = "\n".join(line.rstrip("\n") for line in lines if line)
            transcript.write_text(body + "\n", encoding="utf-8")
            return AgentRun(False, "시간 초과")
        except ProcessLimitExceeded as exc:
            transcript.write_text(f"{exc}\n", encoding="utf-8")
            return AgentRun(False, "하위 프로세스 개수 초과")
        except OSError as exc:
            transcript.write_text(f"opencode 실행 불가: {exc}\n", encoding="utf-8")
            return AgentRun(False, "opencode 실행 불가")
        transcript.write_text(result.stdout + result.stderr, encoding="utf-8")
        self._ensure_alive()
        return AgentRun(result.returncode == 0, _summary(result.stdout))
