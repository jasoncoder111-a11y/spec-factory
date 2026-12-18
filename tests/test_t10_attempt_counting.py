"""T-10 모델 서버 중단은 재시도 횟수에 넣지 않는다 (가짜 모델 서버).

관련: T-10, BR-10, AC-07.1, ERD `attempt.outcome`·`attempt.counted`.
구현 없이 먼저 작성한 테스트다.
"""

from __future__ import annotations

from collections.abc import Sequence

from sf.production.domain import AttemptClose, close_interrupted, close_judged, counted_failures
from sf.production.ports import ChatMessage, ChatReply, ModelServerDown
from sf.production.services import ask_model

MESSAGES = [ChatMessage("user", "계획을 세워라")]


class FakeServer:
    """정해진 답을 주거나, 서버 중단을 흉내 낸다."""

    def __init__(self, reply: ChatReply | None = None) -> None:
        self._reply = reply
        self.calls: list[tuple[list[ChatMessage], int]] = []

    def chat(self, messages: Sequence[ChatMessage], max_tokens: int) -> ChatReply:
        self.calls.append((list(messages), max_tokens))
        if self._reply is None:
            raise ModelServerDown("연결 거부: 127.0.0.1:8081")
        return self._reply


def test_interrupted_attempt_is_aborted_and_not_counted() -> None:
    """BR-10, AC-07.1: 끊긴 시도는 outcome=aborted, counted=0."""
    close = close_interrupted()
    assert close == AttemptClose(outcome="aborted", counted=False)


def test_judged_attempt_is_counted() -> None:
    """BR-10: 관문이 판정한 시도는 통과·실패 모두 센다."""
    assert close_judged(passed=True) == AttemptClose(outcome="pass", counted=True)
    assert close_judged(passed=False) == AttemptClose(outcome="fail", counted=True)


def test_counted_failures_skips_interrupted_attempts() -> None:
    """BR-10: 실패 2회 + 서버 중단 3회는 재시도 2회로 센다."""
    closes = [
        close_judged(passed=False),
        close_interrupted(),
        close_interrupted(),
        close_judged(passed=False),
        close_interrupted(),
    ]
    assert counted_failures(closes) == 2


def test_counted_failures_ignores_passes() -> None:
    """BR-10: 통과는 재시도 실패 수에 들어가지 않는다."""
    assert counted_failures([close_judged(passed=True)]) == 0
    assert counted_failures([]) == 0


def test_ask_model_returns_reply_when_server_answers() -> None:
    """T-10: 서버가 답하면 답을 돌려주고 시도는 아직 닫지 않는다."""
    server = FakeServer(ChatReply(content="계획", reasoning="", model="qwen"))
    step = ask_model(server, MESSAGES, max_tokens=512)
    assert step.reply is not None
    assert step.reply.content == "계획"
    assert step.close is None
    assert server.calls == [(MESSAGES, 512)]


def test_ask_model_closes_attempt_uncounted_when_server_dies() -> None:
    """T-10, AC-07.1: 서버가 죽으면 예외를 삼키지 않고 '세지 않는 중단'으로 닫는다."""
    step = ask_model(FakeServer(None), MESSAGES, max_tokens=512)
    assert step.reply is None
    assert step.close == close_interrupted()
    assert step.reason is not None
    assert "127.0.0.1:8081" in step.reason
