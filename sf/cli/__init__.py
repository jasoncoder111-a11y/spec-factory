"""sf 명령 진입점: 해석·출력 형식·종료 코드·조립 (아키텍처 §7.1, 7-cli-spec.md)."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from sf.adapters.store import SchemaVersionError, open_store

EXIT_USAGE = 3
DEFAULT_DB = Path(".sf") / "factory.sqlite3"


def _db_path() -> Path:
    return Path(os.environ.get("SF_DB", str(DEFAULT_DB)))


def _header(command: str) -> str:
    return f"sf {command} · 프로젝트 없음 · 실행 ID 없음"


def main(argv: Sequence[str] | None = None) -> int:
    """sf 명령을 실행하고 종료 코드를 돌려준다 (7-cli-spec §1)."""
    command = " ".join(argv or [])
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        open_store(path).close()
    except SchemaVersionError as exc:
        print(_header(command))
        print(f"[실패] DB 스키마 버전 불일치: 현재 {exc.current}, 기대 {exc.expected} ({path})")
        print("다음: 이 버전의 sf에 맞는 DB를 쓰거나 SF_DB로 다른 경로를 지정한 뒤 다시 실행")
        return EXIT_USAGE
    print(_header(command))
    print("[실패] 실행할 명령이 없습니다. 사용법: sf <명령> [옵션]")
    print("다음: sf <명령>")
    return EXIT_USAGE
