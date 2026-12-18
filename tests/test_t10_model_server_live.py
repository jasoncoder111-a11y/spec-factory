"""T-10 실제 모델 서버 계약 테스트 (SF_LIVE_MODEL_URL 이 있을 때만).

관련: T-10, 아키텍처 §2.1 L. 기록된 응답 테스트와 같은 계약을 실제 서버로 확인한다.
예: SF_LIVE_MODEL_KIND=llama.cpp SF_LIVE_MODEL_URL=http://127.0.0.1:8082 \
    pytest tests/test_t10_model_server_live.py
서버가 없는 주소(SF_LIVE_DEAD_URL, 기본 127.0.0.1:9)로 중단 예외도 확인한다.
"""

from __future__ import annotations

import os

import pytest

from sf.adapters.model_server import OpenAICompatibleServer
from sf.production.ports import ChatMessage, ModelServerDown

LIVE_URL = os.environ.get("SF_LIVE_MODEL_URL")
LIVE_KIND = os.environ.get("SF_LIVE_MODEL_KIND", "llama.cpp")
LIVE_MODEL = os.environ.get("SF_LIVE_MODEL_NAME", "default")
DEAD_URL = os.environ.get("SF_LIVE_DEAD_URL", "http://127.0.0.1:9")

needs_live = pytest.mark.skipif(not LIVE_URL, reason="SF_LIVE_MODEL_URL 없음 (실제 서버 시험)")


@needs_live
def test_live_server_answers() -> None:
    """T-10: 실제 서버가 OpenAI 호환 응답을 돌려준다."""
    server = OpenAICompatibleServer(LIVE_KIND, model=LIVE_MODEL, base_url=LIVE_URL)
    reply = server.chat([ChatMessage("user", "Reply with the single word OK.")], max_tokens=256)
    assert "OK" in reply.content
    assert reply.model


def test_dead_port_raises_model_server_down() -> None:
    """T-10, AC-07.1: 듣는 서버가 없는 localhost 포트는 ModelServerDown (실제 소켓)."""
    server = OpenAICompatibleServer(LIVE_KIND, model=LIVE_MODEL, base_url=DEAD_URL, timeout=5)
    with pytest.raises(ModelServerDown):
        server.chat([ChatMessage("user", "x")], max_tokens=1)
