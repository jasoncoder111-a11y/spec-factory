"""재현 실행 기록의 SQLite 구현 (T-32, F-11, ERD run kind=replay)."""

from __future__ import annotations

import sqlite3
import uuid

from sf.adapters.evidence_store import SqliteEvidenceRepository


class SqliteReplayRepository(SqliteEvidenceRepository):
    """증거 묶음 조회(package_id·pack)에 run(kind=replay) 쓰기를 더한다."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        super().__init__(conn)
        self._db = conn

    def start_replay_run(self, run_key: str, device: str, commit: str, started_at: str) -> str:
        run_id = str(uuid.uuid4())
        self._db.execute(
            "INSERT INTO run (id, created_at, run_key, kind, device, commit_sha, started_at) "
            "VALUES (?, ?, ?, 'replay', ?, ?, ?)",
            (run_id, started_at, run_key, device, commit, started_at),
        )
        return run_id

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None:
        self._db.execute(
            "UPDATE run SET ended_at = ?, verdict = ? WHERE id = ?", (ended_at, verdict, run_id)
        )
