"""T-30 마감 준비에서 찾은 결함의 시험: 템플릿 고정 누락, 실행 번호 겹침, 승인 시각의 시간대.

관련: T-30, F-15, BR-18, 7-cli-spec §1.2·§5. 구현 없이 먼저 작성했다.
시범의 실제 명령을 차례로 돌리다 찾은 것이다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest

from sf.cli.output import new_run_id
from sf.release.report import local_time

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "project"


@pytest.fixture
def seoul(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "Asia/Seoul")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_template_e2e_requirements_pin_playwright_dependencies() -> None:
    """playwright 는 greenlet 을 요구한다. 고정이 없으면 sf build-kit 이 최종 승인 뒤에 멈춘다."""
    text = (TEMPLATE / "e2e" / "requirements.txt").read_text(encoding="utf-8")
    pins = dict(line.split("==") for line in text.splitlines() if line and not line.startswith("#"))
    assert "playwright" in pins
    assert pins.get("greenlet", "").count(".") == 2


def test_run_ids_do_not_collide_when_commands_start_together(tmp_path: Path) -> None:
    """두 명령을 동시에 실행해도 실행 폴더가 겹쳐 죽지 않는다."""
    with ThreadPoolExecutor(16) as pool:
        ids = list(pool.map(lambda _: new_run_id(tmp_path, date(2026, 12, 23)), range(64)))
    assert sorted(ids, key=lambda i: int(i.rsplit("-", 1)[1])) == [
        f"RUN-20261223-{n}" for n in range(1, 65)
    ]


def test_local_time_uses_this_pc_time_zone(seoul: None) -> None:
    """공장 DB 의 UTC 시각은 이 PC 의 시간대로 보인다. 자정을 넘으면 날짜도 바뀐다."""
    assert local_time("2026-12-22T21:28:08.774934+00:00") == "2026-12-23 06:28"
    assert local_time("2026-12-22T21:28:08Z") == "2026-12-23 06:28"
