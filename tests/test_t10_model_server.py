"""T-10 모델 서버 어댑터 계약 테스트 (기록된 응답, 네트워크 호출 없음).

관련: T-10, 아키텍처 §2.1(L·I)·§8, BR-10, AC-07.1, NFR-03.
llama.cpp·Ollama·MLX 세 서버가 같은 계약을 통과해야 한다(리스코프 치환).
기록은 2026-12-18 맥북에서 실제 서버로 받은 응답이다 (tests/fixtures/t10_model_server):
llama.cpp b8680 + gpt-oss-20b, Ollama 0.40.17 + exaone3.5:2.4b,
mlx-lm 0.32.2 + Qwen2.5-0.5B-Instruct-4bit. 구현 없이 먼저 작성한 테스트다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sf.adapters.model_server import SERVER_KINDS, OpenAICompatibleServer
from sf.production.ports import ChatMessage, ModelRequestRejected, ModelServerDown

FIXTURES = Path(__file__).parent / "fixtures" / "t10_model_server"
KINDS = {"llama.cpp": "llamacpp", "ollama": "ollama", "mlx": "mlx"}
MESSAGES = [
    ChatMessage("system", "Answer briefly."),
    ChatMessage("user", "Reply with the single word OK."),
]


def _recorded(kind: str, name: str) -> bytes:
    return (FIXTURES / f"{KINDS[kind]}_{name}.json").read_bytes()


class ReplayTransport:
    """요청을 기록하고 기록된 응답(상태 코드, 본문)을 돌려준다."""

    def __init__(self, status: int = 200, body: bytes = b"", error: Exception | None = None):
        self.requests: list[tuple[str, bytes, float]] = []
        self._status = status
        self._body = body
        self._error = error

    def __call__(self, url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        self.requests.append((url, body, timeout))
        if self._error is not None:
            raise self._error
        return self._status, self._body


def _server(kind: str, transport: ReplayTransport) -> OpenAICompatibleServer:
    return OpenAICompatibleServer(kind, model="m", transport=transport)


def test_three_server_kinds_are_registered_with_loopback_defaults() -> None:
    """T-10: 세 서버가 등록표에 있고 기본 주소는 모두 localhost다 (NFR-03)."""
    assert set(SERVER_KINDS) == set(KINDS)
    for url in SERVER_KINDS.values():
        assert url.startswith("http://127.0.0.1:")


@pytest.mark.parametrize("kind", list(KINDS))
def test_chat_returns_content_from_recorded_reply(kind: str) -> None:
    """T-10, 아키텍처 §2.1 L: 세 서버의 실제 응답에서 같은 방식으로 답을 꺼낸다."""
    transport = ReplayTransport(body=_recorded(kind, "chat"))
    reply = _server(kind, transport).chat(MESSAGES, max_tokens=256)
    assert reply.content.strip() == "OK"
    assert reply.model


@pytest.mark.parametrize("kind", list(KINDS))
def test_chat_sends_openai_compatible_request(kind: str) -> None:
    """T-10: POST <주소>/v1/chat/completions, 모델·메시지·max_tokens 를 보낸다."""
    transport = ReplayTransport(body=_recorded(kind, "chat"))
    OpenAICompatibleServer(kind, model="gpt-oss-20b", transport=transport, timeout=30).chat(
        MESSAGES, max_tokens=64
    )
    url, body, timeout = transport.requests[0]
    assert url == SERVER_KINDS[kind] + "/v1/chat/completions"
    payload = json.loads(body)
    assert payload["model"] == "gpt-oss-20b"
    assert payload["max_tokens"] == 64
    assert payload["messages"] == [
        {"role": "system", "content": "Answer briefly."},
        {"role": "user", "content": "Reply with the single word OK."},
    ]
    assert timeout == 30


def test_reasoning_is_kept_apart_from_content() -> None:
    """T-10: 생각 과정(llama.cpp reasoning_content)은 답과 따로 담는다."""
    reply = _server("llama.cpp", ReplayTransport(body=_recorded("llama.cpp", "chat"))).chat(
        MESSAGES, max_tokens=256
    )
    assert reply.content == "OK"
    assert "single word OK" in reply.reasoning


def test_ollama_reasoning_field_is_read() -> None:
    """T-10: Ollama 는 생각 과정을 reasoning 필드에 담는다."""
    body = json.dumps(
        {"model": "x", "choices": [{"message": {"content": "OK", "reasoning": "생각"}}]}
    ).encode()
    reply = _server("ollama", ReplayTransport(body=body)).chat(MESSAGES, max_tokens=8)
    assert reply.reasoning == "생각"


def test_reply_without_reasoning_has_empty_reasoning() -> None:
    """T-10: 생각 과정이 없는 응답(Ollama exaone, MLX)은 빈 문자열."""
    reply = _server("mlx", ReplayTransport(body=_recorded("mlx", "chat"))).chat(
        MESSAGES, max_tokens=256
    )
    assert reply.reasoning == ""


@pytest.mark.parametrize("kind", list(KINDS))
def test_connection_refused_becomes_model_server_down(kind: str) -> None:
    """T-10, AC-07.1: 서버가 죽어 연결이 거부되면 도메인 예외 ModelServerDown."""
    transport = ReplayTransport(error=ConnectionRefusedError(61, "Connection refused"))
    with pytest.raises(ModelServerDown):
        _server(kind, transport).chat(MESSAGES, max_tokens=8)


@pytest.mark.parametrize("kind", list(KINDS))
def test_timeout_becomes_model_server_down(kind: str) -> None:
    """T-10, AC-07.1: 응답 시간 초과도 서버 중단으로 본다."""
    transport = ReplayTransport(error=TimeoutError("timed out"))
    with pytest.raises(ModelServerDown):
        _server(kind, transport).chat(MESSAGES, max_tokens=8)


@pytest.mark.parametrize("kind", list(KINDS))
def test_server_error_status_becomes_model_server_down(kind: str) -> None:
    """T-10, AC-07.1: 5xx(예: Metal 메모리 부족 'Compute error')는 서버 중단."""
    body = b'{"error":{"code":500,"message":"Compute error.","type":"server_error"}}'
    with pytest.raises(ModelServerDown, match="500"):
        _server(kind, ReplayTransport(status=500, body=body)).chat(MESSAGES, max_tokens=8)


@pytest.mark.parametrize("kind", list(KINDS))
def test_garbled_reply_becomes_model_server_down(kind: str) -> None:
    """T-10: 응답이 끊겨 JSON 이 아니면 서버 중단으로 본다."""
    with pytest.raises(ModelServerDown):
        _server(kind, ReplayTransport(body=b'{"choices": [')).chat(MESSAGES, max_tokens=8)


@pytest.mark.parametrize("kind", list(KINDS))
def test_rejected_request_is_not_server_down(kind: str) -> None:
    """T-10: 4xx(잘못된 요청·없는 모델)는 서버 중단이 아니라 요청 거부다. 기록된 실제 응답."""
    status = 404 if kind == "ollama" else 400
    transport = ReplayTransport(status=status, body=_recorded(kind, "badreq"))
    with pytest.raises(ModelRequestRejected) as info:
        _server(kind, transport).chat(MESSAGES, max_tokens=8)
    assert not isinstance(info.value, ModelServerDown)
    assert str(status) in str(info.value)


def test_unknown_kind_is_rejected() -> None:
    """T-10: 등록표에 없는 서버 종류는 받지 않는다."""
    with pytest.raises(ValueError, match="vllm"):
        OpenAICompatibleServer("vllm", model="m")


@pytest.mark.parametrize(
    "url", ["http://10.0.0.5:8080", "https://example.com", "http://192.168.0.2:11434"]
)
def test_non_loopback_url_is_rejected(url: str) -> None:
    """T-10, NFR-03: 모델 추론은 localhost 서버로만 한다."""
    with pytest.raises(ValueError, match="localhost"):
        OpenAICompatibleServer("llama.cpp", model="m", base_url=url)


@pytest.mark.parametrize(
    "url", ["http://localhost:8082", "http://127.0.0.1:8082/", "http://[::1]:8082"]
)
def test_loopback_url_is_accepted_without_trailing_slash(url: str) -> None:
    """T-10: localhost·127.0.0.1·::1 주소는 받고 끝의 / 는 뗀다."""
    transport = ReplayTransport(body=_recorded("llama.cpp", "chat"))
    OpenAICompatibleServer("llama.cpp", model="m", base_url=url, transport=transport).chat(
        MESSAGES, max_tokens=8
    )
    assert transport.requests[0][0] == url.rstrip("/") + "/v1/chat/completions"
