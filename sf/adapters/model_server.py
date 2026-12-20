"""모델 서버 어댑터: ModelServer 포트 구현 (T-10, 아키텍처 §2.1 L·O, §8).

llama.cpp `llama-server`, Ollama, MLX `mlx_lm.server` 는 모두 OpenAI 호환
`/v1/chat/completions` 를 연다. 서버마다 다른 것은 기본 주소뿐이라 클래스 하나와
등록표(SERVER_KINDS)로 다룬다. 새 서버는 등록표에 항목을 더해 붙인다(개방·폐쇄).
모델 추론은 localhost 서버로만 한다 (NFR-03).
T-11: 문서 평가 모델(ReviewModel 포트)은 같은 서버에 질문 하나를 보내는 얇은 감싸개다.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

from sf.gate.ports import ReviewerUnavailable
from sf.production.ports import ChatMessage, ChatReply, ModelRequestRejected, ModelServerDown
from sf.spec.ports import ReviewModel, ReviewModelUnavailable

# 서버 종류 → 기본 주소 (각 서버의 기본 포트).
SERVER_KINDS: dict[str, str] = {
    "llama.cpp": "http://127.0.0.1:8080",
    "ollama": "http://127.0.0.1:11434",
    "mlx": "http://127.0.0.1:8080",
}

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_CHAT_PATH = "/v1/chat/completions"
# 생각 과정 필드: llama.cpp 는 reasoning_content, Ollama 는 reasoning.
_REASONING_KEYS = ("reasoning_content", "reasoning")

# 응답 하나를 기다리는 시간. 허용한 8,192토큰을 느린 속도(초당 5토큰)로도 다 쓸 수 있어야 한다.
# 600초였을 때 9B 가 계획을 쓰는 도중에 끊겼다 (T-22 시범 T-09).
REPLY_TIMEOUT_SECONDS = 1800.0

# (주소, 요청 본문, 시간 제한) → (상태 코드, 응답 본문). 연결 실패는 OSError 를 던진다.
Transport = Callable[[str, bytes, float], tuple[int, bytes]]


def http_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
    """JSON 을 POST 한다. HTTP 오류 상태도 (상태, 본문)으로 돌려준다."""
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310 (주소는 localhost http 로 검사됨)
            return int(response.status), bytes(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _loopback_url(url: str) -> str:
    host = urlsplit(url).hostname
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(f"모델 서버는 localhost 주소만 쓴다 (NFR-03): {url}")
    return url.rstrip("/")


def _parse_reply(body: bytes) -> ChatReply:
    try:
        data: dict[str, Any] = json.loads(body)
        message: dict[str, Any] = data["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ModelServerDown(f"응답을 읽을 수 없다(끊긴 응답): {body[:200]!r}") from exc
    reasoning = next((message[key] for key in _REASONING_KEYS if message.get(key)), "")
    return ChatReply(
        content=message.get("content") or "",
        reasoning=str(reasoning),
        model=str(data.get("model", "")),
    )


class OpenAICompatibleServer:
    """OpenAI 호환 채팅 API 를 여는 로컬 모델 서버 (llama.cpp·Ollama·MLX)."""

    def __init__(
        self,
        kind: str,
        model: str,
        base_url: str | None = None,
        transport: Transport = http_post,
        timeout: float = REPLY_TIMEOUT_SECONDS,
    ) -> None:
        if kind not in SERVER_KINDS:
            raise ValueError(
                f"등록되지 않은 모델 서버 종류: {kind} (가능: {', '.join(SERVER_KINDS)})"
            )
        self._url = _loopback_url(base_url or SERVER_KINDS[kind]) + _CHAT_PATH
        self._model = model
        self._transport = transport
        self._timeout = timeout

    def chat(self, messages: Sequence[ChatMessage], max_tokens: int) -> ChatReply:
        payload = {
            "model": self._model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "max_tokens": max_tokens,
        }
        try:
            status, body = self._transport(
                self._url, json.dumps(payload).encode("utf-8"), self._timeout
            )
        except OSError as exc:  # 연결 거부·시간 초과(TimeoutError)·URLError 모두 OSError
            raise ModelServerDown(f"모델 서버 연결 실패 {self._url}: {exc}") from exc
        if status >= 500:
            raise ModelServerDown(f"모델 서버 오류 {status}: {body[:200]!r}")
        if status >= 400:
            raise ModelRequestRejected(f"모델 서버가 요청을 거부 {status}: {body[:200]!r}")
        return _parse_reply(body)


class ServerReviewModel:
    """ReviewModel 포트 구현: 질문 하나를 모델 서버에 보내고 답 본문을 돌려준다 (T-11)."""

    def __init__(self, server: OpenAICompatibleServer, name: str) -> None:
        self._server = server
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    def ask(self, prompt: str, max_tokens: int) -> str:
        try:
            return self._server.chat([ChatMessage("user", prompt)], max_tokens).content
        except (ModelServerDown, ModelRequestRejected) as exc:
            raise ReviewModelUnavailable(str(exc)) from exc


class GateReviewer:
    """Reviewer 포트(sf.gate) 구현: 평가 모델을 그대로 쓰고 연결 실패만 바꿔 올린다 (T-19)."""

    def __init__(self, model: ReviewModel) -> None:
        self._model = model

    @property
    def name(self) -> str:
        return self._model.name

    def ask(self, prompt: str, max_tokens: int) -> str:
        try:
            return self._model.ask(prompt, max_tokens)
        except ReviewModelUnavailable as exc:
            raise ReviewerUnavailable(str(exc)) from exc
