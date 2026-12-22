"""증거 묶음 기록의 SQLite 구현 (T-29, F-10, ERD evidence_pack)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from typing import Any

from sf.release.ports import (
    GateCheckRow,
    GateRecord,
    NewPack,
    PackRecord,
    ReadyRelease,
    SpecDocument,
)

_READY = """
SELECT r.id, r.version, r.commit_sha, r.final_approval_id, p.path, k.path, k.sha256,
       b.package_sha256, u.path, u.sha256,
       (SELECT run.run_key FROM gate_result g JOIN run ON run.id = g.run_id
        WHERE g.gate = 'build' AND g.verdict = 'pass' AND g.commit_sha = r.commit_sha
        ORDER BY g.created_at = b.imported_at DESC, g.rowid DESC LIMIT 1)
FROM release r
JOIN release_bundle u ON u.release_id = r.id
JOIN build_result b ON b.id = u.build_result_id
JOIN build_kit k ON k.id = b.build_kit_id
LEFT JOIN evidence_pack p ON p.release_id = r.id
WHERE r.package_id = ? AND r.status = 'ready'
ORDER BY r.created_at DESC, r.rowid DESC LIMIT 1
"""
_APPROVALS = """
SELECT id, stage, approver, decision, decided_at, target_ref, target_hash, comment,
       invalidated_at IS NULL
FROM approval WHERE id = :final
   OR (target_kind = 'document' AND target_hash IN
       (SELECT content_hash FROM spec_document WHERE package_id = :package))
   OR id = (SELECT id FROM approval WHERE stage = 'backend' AND decision = 'approved'
            AND decided_at <= (SELECT decided_at FROM approval WHERE id = :final)
            ORDER BY decided_at DESC, rowid DESC LIMIT 1)
ORDER BY decided_at, rowid
"""
_ATTEMPTS = """
SELECT a.id, i.task_key, a.seq, a.role, a.author, a.outcome, a.prompt_version, a.started_at,
       a.ended_at, a.prompt_path, a.response_path
FROM attempt a JOIN issue i ON i.id = a.issue_id WHERE i.package_id = ?
ORDER BY i.rowid, a.seq
"""
_ATTEMPT_FIELDS = ("issue", "seq", "role", "author", "outcome", "prompt_version", "started_at",
                   "ended_at", "prompt", "response")  # fmt: skip


class SqliteEvidenceRepository:
    """증거 묶음에 넣을 기록 조회와 evidence_pack 쓰기."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def _all(self, sql: str, *args: object) -> list[Any]:
        return self._conn.execute(sql, args).fetchall()

    def package_id(self, name: str) -> str | None:
        rows = self._all("SELECT id FROM spec_package WHERE name = ?", name)
        return str(rows[0][0]) if rows else None

    def ready_release(self, package_id: str) -> ReadyRelease | None:
        rows = self._all(_READY, package_id)
        return ReadyRelease(*(*rows[0][:-1], rows[0][-1] or "")) if rows else None

    def pack(self, package_id: str, version: str | None) -> PackRecord | None:
        rows = self._all(
            "SELECT p.id, r.version, r.commit_sha, p.path, p.sha256 FROM evidence_pack p "
            "JOIN release r ON r.id = p.release_id "
            "WHERE r.package_id = ? AND (? IS NULL OR r.version = ?) "
            "ORDER BY p.created_at DESC, p.rowid DESC LIMIT 1",
            package_id, version, version,
        )  # fmt: skip
        return PackRecord(*rows[0]) if rows else None

    def documents(self, package_id: str) -> list[SpecDocument]:
        rows = self._all(
            "SELECT kind, version, path, content_hash FROM spec_document WHERE package_id = ? "
            "ORDER BY created_at, rowid",
            package_id,
        )
        return sorted({r[0]: SpecDocument(*r) for r in rows}.values(), key=lambda d: d.path)

    def items(self, package_id: str) -> list[tuple[str, str, str, str]]:
        return self._all(
            "SELECT item_key, kind, title, content_hash FROM spec_item WHERE package_id = ? "
            "ORDER BY item_key",
            package_id,
        )

    def links(self, package_id: str) -> list[tuple[str, str]]:
        return self._all(
            "SELECT f.item_key, t.item_key FROM trace_link l "
            "JOIN spec_item f ON f.id = l.from_item_id JOIN spec_item t ON t.id = l.to_item_id "
            "WHERE f.package_id = ?",
            package_id,
        )

    def approvals(self, package_id: str, final_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(_APPROVALS, {"final": final_id, "package": package_id})
        return [self._approval(row) for row in rows.fetchall()]

    def _approval(self, row: tuple[Any, ...]) -> dict[str, Any]:
        key, stage, approver, decision, decided_at, target, target_hash, comment, valid = row
        items = self._all(
            "SELECT item_no, item_text, result, comment FROM approval_check_item "
            "WHERE approval_id = ? ORDER BY item_no",
            key,
        )
        findings = self._all(
            "SELECT finding_text, decision, reason FROM approval_finding "
            "WHERE approval_id = ? ORDER BY rowid",
            key,
        )
        return {
            "stage": stage, "approver": approver, "decision": decision, "decided_at": decided_at,
            "target": target, "target_hash": target_hash, "comment": comment, "valid": bool(valid),
            "items": [dict(zip(("no", "text", "result", "comment"), i, strict=True))
                      for i in items],
            "findings": [dict(zip(("text", "decision", "reason"), f, strict=True))
                         for f in findings],
        }  # fmt: skip

    def last_gate(self, gate: str, commit: str) -> GateRecord | None:
        rows = self._all(
            "SELECT g.id, r.run_key, coalesce(r.ended_at, g.created_at) FROM gate_result g "
            "JOIN run r ON r.id = g.run_id "
            "WHERE g.gate = ? AND g.commit_sha = ? AND g.verdict = 'pass' "
            "ORDER BY g.created_at DESC, g.rowid DESC LIMIT 1",
            gate, commit,
        )  # fmt: skip
        if not rows:
            return None
        gate_id, run_key, finished_at = rows[0]
        checks = self._all(
            "SELECT check_no, check_name, tool, tool_version, verdict, metric, output_path "
            "FROM check_result WHERE gate_result_id = ? ORDER BY check_no",
            gate_id,
        )
        return GateRecord(gate, run_key, commit, finished_at,
                          tuple(GateCheckRow(*c) for c in checks))  # fmt: skip

    def attempts(self, package_id: str) -> list[dict[str, Any]]:
        return [self._attempt(row) for row in self._all(_ATTEMPTS, package_id)]

    def _attempt(self, row: tuple[Any, ...]) -> dict[str, Any]:
        failed = self._all(
            "SELECT c.check_no, c.check_name, c.metric FROM check_result c "
            "JOIN gate_result g ON g.id = c.gate_result_id "
            "WHERE g.attempt_id = ? AND c.verdict = 'fail' ORDER BY g.rowid, c.check_no",
            row[0],
        )
        body = dict(zip(_ATTEMPT_FIELDS, row[1:], strict=True))
        names = ("no", "name", "metric")
        return {**body, "failed_checks": [dict(zip(names, f, strict=True)) for f in failed]}

    def models(self, package_id: str) -> list[Mapping[str, Any]]:
        rows = self._all(
            "SELECT name, model_hash, quantization, context_length, sampling, license "
            "FROM model_profile WHERE id IN (SELECT a.model_profile_id FROM attempt a "
            "JOIN issue i ON i.id = a.issue_id WHERE i.package_id = ?) ORDER BY rowid",
            package_id,
        )
        return [{"name": name, "hash": model_hash, "quantization": quantization,
                 "context_length": context, "sampling": json.loads(sampling), "license": licence}
                for name, model_hash, quantization, context, sampling, licence in rows]  # fmt: skip

    def open_issues(self, package_id: str) -> list[tuple[str, str, str]]:
        return self._all(
            "SELECT task_key, title, state FROM issue WHERE package_id = ? AND state <> 'done' "
            "ORDER BY rowid",
            package_id,
        )

    def add_pack(self, pack: NewPack, created_at: str) -> str:
        pack_id = str(uuid.uuid4())
        self._conn.execute(
            "INSERT INTO evidence_pack (id, created_at, release_id, previous_id, path, sha256, "
            "summary_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (pack_id, created_at, pack.release_id, pack.previous_id, pack.path, pack.sha256,
             pack.summary_path),
        )  # fmt: skip
        self._conn.commit()
        return pack_id
