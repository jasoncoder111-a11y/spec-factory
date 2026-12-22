"""공장 SQLite 저장소 어댑터 (T-03, ERD §4·§7, NFR-15).

스키마 원본은 같은 패키지의 `schema.sql`(docs/schema.sql 과 같은 내용)이다.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

from sf.approval.domain import CheckAnswer, FindingAnswer
from sf.approval.ports import ApprovalRecord, NewApproval
from sf.gate.backend import BackendChecks, GateCheck
from sf.production.domain import AttemptClose, PlanTask
from sf.production.ports import (
    AttemptRow,
    AttemptTime,
    AttemptTrace,
    DetailIssue,
    FailedCheck,
    GateOutcome,
    IssueRecord,
    ModelProfile,
    NewAttempt,
    RunIssue,
)
from sf.release.domain import BUILD_RESULT_SCHEMA, Component
from sf.release.ports import (
    BackendApprovalRecord,
    BuildImport,
    FinalApprovalRecord,
    GatePass,
    KitRecord,
    NewKit,
)
from sf.spec.ports import (
    CheckRecord,
    DocumentRecord,
    ItemRecord,
    ItemSummary,
    LinkRecord,
    ReviewRecord,
    ReviewRow,
    TraceRef,
)

SCHEMA_VERSION = 2
UPGRADABLE_VERSION = 1  # 이 버전만 올린다 (ERD §4.3)
_UPGRADED_TABLE = "gate_result"  # v1 → v2: gate CHECK 에 'e2e' 추가 (T-23)
_TABLE_DDL_RE = r"CREATE TABLE {name} \(.*?\n\) STRICT;"


class SchemaVersionError(Exception):
    """DB의 user_version이 코드의 기대값과 다르다 (ERD §7, NFR-15)."""

    def __init__(self, current: int, expected: int = SCHEMA_VERSION) -> None:
        self.current = current
        self.expected = expected
        super().__init__(f"DB 스키마 버전 불일치: 현재 {current}, 기대 {expected}")


class SchemaUpgradeError(SchemaVersionError):
    """v1 → v2 업그레이드 검증에 실패해 되돌렸다. 백업 파일 위치를 알린다 (ERD §4.3)."""

    def __init__(self, reason: str, backup: Path) -> None:
        super().__init__(UPGRADABLE_VERSION)
        self.reason = reason
        self.backup = backup
        self.args = (f"DB 스키마 업그레이드 실패({reason}), 백업: {backup}",)


def _schema_sql() -> str:
    return files("sf.adapters").joinpath("schema.sql").read_text(encoding="utf-8")


def open_store(path: Path) -> sqlite3.Connection:
    """저장소를 연다. 폴더는 만들어 두고 새 파일이면 스키마를 적용, 아니면 버전을 확인한다.

    v1 이면 `<파일>.v1.bak` 으로 백업한 뒤 v2 로 올린다 (ERD §4.3). 그 밖의 버전은 오류.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists() or path.stat().st_size == 0
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    if is_new:
        conn.executescript(_schema_sql())
        return conn
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if current == UPGRADABLE_VERSION:
        try:
            _upgrade_v1(conn, path.with_name(f"{path.name}.v1.bak"))
        except BaseException:
            conn.close()
            raise
    elif current != SCHEMA_VERSION:
        conn.close()
        raise SchemaVersionError(current)
    return conn


def _schema_objects(conn: sqlite3.Connection, table: str | None = None) -> list[tuple[str, str]]:
    """(종류, 이름) 목록. table 을 주면 그 표에 딸린 트리거·인덱스의 (종류, SQL)."""
    if table is None:
        rows = conn.execute(
            "SELECT type, name FROM sqlite_schema WHERE type IN ('trigger', 'index') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
    else:
        rows = conn.execute(
            "SELECT type, sql FROM sqlite_schema WHERE tbl_name = ? "
            "AND type IN ('trigger', 'index') AND sql IS NOT NULL ORDER BY type, name",
            (table,),
        )
    return [(str(kind), str(text)) for kind, text in rows]


def _table_ddl(name: str) -> str:
    """schema.sql 에서 표 하나의 CREATE TABLE 문."""
    match = re.search(_TABLE_DDL_RE.format(name=name), _schema_sql(), re.DOTALL)
    if match is None:
        raise RuntimeError(f"schema.sql 에 {name} 표가 없습니다")
    return match.group(0)


def _rebuild_table(conn: sqlite3.Connection, table: str) -> None:
    """SQLite 표 재작성 절차: 새 표 → 행 복사 → 옛 표 삭제 → 이름 바꾸기 → 트리거·인덱스 복원."""
    extras = _schema_objects(conn, table)
    columns = ", ".join(str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})"))
    temp = f"{table}_v2_new"
    conn.execute(_table_ddl(table).replace(f"CREATE TABLE {table} ", f"CREATE TABLE {temp} ", 1))
    conn.execute(f"INSERT INTO {temp} ({columns}) SELECT {columns} FROM {table}")  # nosec B608
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {temp} RENAME TO {table}")
    for _kind, sql in extras:
        conn.execute(sql)


def _verify_upgrade(conn: sqlite3.Connection, objects: list[tuple[str, str]], rows: int) -> str:
    """올린 뒤 확인. 문제가 없으면 빈 문자열."""
    if conn.execute("PRAGMA foreign_key_check").fetchall():
        return "foreign_key_check 위반"
    if _schema_objects(conn) != objects:
        return "트리거·인덱스 목록이 달라짐"
    if conn.execute(f"SELECT count(*) FROM {_UPGRADED_TABLE}").fetchone()[0] != rows:
        return f"{_UPGRADED_TABLE} 행 수가 달라짐"
    return ""


def _upgrade_v1(conn: sqlite3.Connection, backup: Path) -> None:
    """v1 → v2 (ERD §4.3). 백업 → foreign_keys 끄기 → 한 트랜잭션 안에서 재작성·확인."""
    with sqlite3.connect(backup) as target:
        conn.backup(target)
    target.close()
    objects = _schema_objects(conn)
    rows = int(conn.execute(f"SELECT count(*) FROM {_UPGRADED_TABLE}").fetchone()[0])
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _rebuild_table(conn, _UPGRADED_TABLE)
        problem = _verify_upgrade(conn, objects, rows)
        if problem:
            raise SchemaUpgradeError(problem, backup)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    except BaseException:
        conn.execute("ROLLBACK")
        conn.execute("PRAGMA foreign_keys = ON")
        raise
    conn.execute("COMMIT")
    conn.execute("PRAGMA foreign_keys = ON")


def _new_id() -> str:
    return str(uuid.uuid4())


class SqliteSpecRepository:
    """명세 저장소의 SQLite 구현 (T-08, ERD spec_package·spec_document·spec_item·trace_link).

    T-09: 문서 상태 읽기와 spec_check 기록.
    T-11: review 기록과 문서 평가완료 표시.
    """

    def __init__(self, conn: sqlite3.Connection, new_id: Callable[[], str] = _new_id) -> None:
        self._conn = conn
        self._new_id = new_id

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """BEGIN … COMMIT, 예외면 ROLLBACK (연결은 자동 커밋 모드)."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def _one(self, sql: str, *params: object) -> str | None:
        row = self._conn.execute(sql, params).fetchone()
        return None if row is None else str(row[0])

    def find_package_id(self, name: str) -> str | None:
        return self._one("SELECT id FROM spec_package WHERE name = ?", name)

    def add_package(self, package_id: str, created_at: str, name: str, root_path: str) -> None:
        self._conn.execute(
            "INSERT INTO spec_package (id, created_at, name, root_path) VALUES (?, ?, ?, ?)",
            (package_id, created_at, name, root_path),
        )

    def find_document_hash(self, package_id: str, kind: str, version: str) -> str | None:
        return self._one(
            "SELECT content_hash FROM spec_document WHERE package_id = ? AND kind = ? "
            "AND version = ?",
            package_id,
            kind,
            version,
        )

    def latest_document_id(self, package_id: str, kind: str) -> str | None:
        """같은 종류에서 뒤 버전이 없는 문서(버전 사슬의 끝)."""
        return self._one(
            "SELECT d.id FROM spec_document d WHERE d.package_id = ? AND d.kind = ? "
            "AND NOT EXISTS (SELECT 1 FROM spec_document n WHERE n.prev_document_id = d.id) "
            "ORDER BY d.created_at DESC, d.id LIMIT 1",
            package_id,
            kind,
        )

    def document_status(self, package_id: str, kind: str, version: str) -> str | None:
        return self._one(
            "SELECT status FROM spec_document WHERE package_id = ? AND kind = ? AND version = ?",
            package_id,
            kind,
            version,
        )

    def add_check(self, record: CheckRecord) -> None:
        self._conn.execute(
            "INSERT INTO spec_check (id, created_at, package_id, package_hash, verdict, "
            "violation_count, report_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                self._new_id(),
                record.created_at,
                record.package_id,
                record.package_hash,
                record.verdict,
                record.violation_count,
                record.report_path,
            ),
        )

    def document_id(self, package_id: str, kind: str, version: str) -> str | None:
        return self._one(
            "SELECT id FROM spec_document WHERE package_id = ? AND kind = ? AND version = ?",
            package_id,
            kind,
            version,
        )

    def add_review(self, record: ReviewRecord) -> None:
        self._conn.execute(
            "INSERT INTO review (id, created_at, document_id, reviewer_model, criterion, score, "
            "finding_count, report_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                self._new_id(),
                record.created_at,
                record.document_id,
                record.reviewer_model,
                record.criterion,
                record.score,
                record.finding_count,
                record.report_path,
            ),
        )

    def reviews_of(self, document_id: str) -> list[ReviewRow]:
        rows = self._conn.execute(
            "SELECT id, created_at, reviewer_model, criterion, report_path FROM review "
            "WHERE document_id = ? ORDER BY created_at, id",
            (document_id,),
        ).fetchall()
        return [ReviewRow(*(str(v) for v in row)) for row in rows]

    def mark_approved(self, document_id: str) -> None:
        self._conn.execute(
            "UPDATE spec_document SET status = 'approved' WHERE id = ?", (document_id,)
        )

    def mark_reviewed(self, document_id: str) -> None:
        self._conn.execute(
            "UPDATE spec_document SET status = 'reviewed' WHERE id = ? AND status = 'draft'",
            (document_id,),
        )

    def add_document(self, record: DocumentRecord) -> None:
        self._conn.execute(
            "INSERT INTO spec_document (id, created_at, package_id, kind, version, path, "
            "content_hash, prev_document_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.id,
                record.created_at,
                record.package_id,
                record.kind,
                record.version,
                record.path,
                record.content_hash,
                record.prev_document_id,
            ),
        )

    def upsert_item(self, record: ItemRecord) -> None:
        self._conn.execute(
            "INSERT INTO spec_item (id, created_at, package_id, document_id, item_key, kind, "
            "title, content_hash, line) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (package_id, item_key) DO UPDATE SET document_id = excluded.document_id, "
            "kind = excluded.kind, title = excluded.title, "
            "content_hash = excluded.content_hash, line = excluded.line",
            (
                record.id,
                record.created_at,
                record.package_id,
                record.document_id,
                record.item_key,
                record.kind,
                record.title,
                record.content_hash,
                record.line,
            ),
        )

    def item_ids_by_key(self, package_id: str) -> dict[str, str]:
        rows = self._conn.execute(
            "SELECT item_key, id FROM spec_item WHERE package_id = ?", (package_id,)
        )
        return {str(key): str(item_id) for key, item_id in rows}

    def replace_links(self, from_item_ids: Sequence[str], links: Sequence[LinkRecord]) -> int:
        """문서·x_req 링크 중 links 에 없는 것은 지우고 없는 것만 넣는다."""
        keep = {link.id for link in links}
        for from_id in from_item_ids:
            stale = self._conn.execute(
                "SELECT id FROM trace_link WHERE from_item_id = ? "
                "AND source IN ('document', 'x_req')",
                (from_id,),
            ).fetchall()
            for (link_id,) in stale:
                if link_id not in keep:
                    self._conn.execute("DELETE FROM trace_link WHERE id = ?", (link_id,))
        inserted = 0
        for link in links:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO trace_link (id, created_at, from_item_id, to_item_id, "
                "link_kind, source) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    link.id,
                    link.created_at,
                    link.from_item_id,
                    link.to_item_id,
                    link.link_kind,
                    link.source,
                ),
            )
            inserted += cur.rowcount
        return inserted

    def item_summaries(self, package_id: str) -> list[ItemSummary]:
        rows = self._conn.execute(
            "SELECT item_key, kind, title FROM spec_item WHERE package_id = ?", (package_id,)
        )
        return [ItemSummary(str(key), str(kind), str(title)) for key, kind, title in rows]

    def trace_refs(self, package_id: str) -> list[TraceRef]:
        rows = self._conn.execute(
            "SELECT f.item_key, t.item_key, l.to_ref, l.link_kind FROM trace_link l "
            "JOIN spec_item f ON f.id = l.from_item_id "
            "LEFT JOIN spec_item t ON t.id = l.to_item_id "
            "WHERE f.package_id = ? ORDER BY l.rowid",
            (package_id,),
        )
        return [TraceRef(*row) for row in rows]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


class SqliteIssueRepository:
    """이슈 저장소의 SQLite 구현 (T-13, ERD issue·issue_dependency, spec_document·spec_check)."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        clock: Callable[[], datetime] = _utc_now,
        new_id: Callable[[], str] = _new_id,
    ) -> None:
        self._conn = conn
        self._clock = clock
        self._new_id = new_id

    def package_id(self, name: str) -> str | None:
        row = self._conn.execute("SELECT id FROM spec_package WHERE name = ?", (name,)).fetchone()
        return None if row is None else str(row[0])

    def document_statuses(self, package_id: str) -> dict[str, str]:
        """종류별로 버전 사슬 끝 문서의 상태."""
        rows = self._conn.execute(
            "SELECT d.kind, d.status FROM spec_document d WHERE d.package_id = ? "
            "AND NOT EXISTS (SELECT 1 FROM spec_document n WHERE n.prev_document_id = d.id) "
            "ORDER BY d.created_at, d.id",
            (package_id,),
        )
        return {str(kind): str(status) for kind, status in rows}

    def latest_check_verdict(self, package_id: str) -> str | None:
        row = self._conn.execute(
            "SELECT verdict FROM spec_check WHERE package_id = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (package_id,),
        ).fetchone()
        return None if row is None else str(row[0])

    def issues(self, package_id: str) -> list[IssueRecord]:
        rows = self._conn.execute(
            "SELECT id, task_key, github_number, title, area, state, branch FROM issue "
            "WHERE package_id = ? ORDER BY rowid",
            (package_id,),
        )
        return [IssueRecord(*row) for row in rows]

    def add_issue(self, package_id: str, task: PlanTask, state: str) -> str:
        issue_id = self._new_id()
        self._conn.execute(
            "INSERT INTO issue (id, created_at, package_id, task_key, title, area, state) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (issue_id, _iso(self._clock()), package_id, task.key, task.title, task.area, state),
        )
        return issue_id

    def add_dependency(self, issue_id: str, depends_on_id: str) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO issue_dependency (issue_id, depends_on_id) VALUES (?, ?)",
            (issue_id, depends_on_id),
        )

    def set_github_number(self, issue_id: str, number: int) -> None:
        self._conn.execute("UPDATE issue SET github_number = ? WHERE id = ?", (number, issue_id))

    def mark_done(self, issue_id: str) -> None:
        self._conn.execute("UPDATE issue SET state = 'done' WHERE id = ?", (issue_id,))

    def reopen_issue(self, issue_id: str, state: str) -> None:
        """다시 할 작업: GitHub 번호를 비우고 상태를 state 로 되돌린다 (AC-18.3)."""
        self._conn.execute(
            "UPDATE issue SET github_number = NULL, state = ? WHERE id = ?", (state, issue_id)
        )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def replan_issue(self, issue_id: str, task: PlanTask) -> None:
        self._conn.execute(
            "UPDATE issue SET title = ?, area = ? WHERE id = ?", (task.title, task.area, issue_id)
        )
        self._conn.execute("DELETE FROM issue_dependency WHERE issue_id = ?", (issue_id,))

    def set_synced_at(self, issue_id: str, synced_at: datetime) -> None:
        self._conn.execute(
            "UPDATE issue SET synced_at = ? WHERE id = ?", (_iso(synced_at), issue_id)
        )


class SqliteApprovalRepository:
    """승인 저장소의 SQLite 구현 (T-12, ERD approval·approval_finding, BR-20)."""

    def __init__(self, conn: sqlite3.Connection, new_id: Callable[[], str] = _new_id) -> None:
        self._conn = conn
        self._new_id = new_id

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def add_approval(self, record: NewApproval) -> str:
        approval_id = self._new_id()
        self._conn.execute(
            "INSERT INTO approval (id, created_at, stage, target_kind, target_ref, target_hash, "
            "approver, decision, comment, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                approval_id,
                record.created_at,
                record.stage,
                record.target_kind,
                record.target_ref,
                record.target_hash,
                record.approver,
                record.decision,
                record.comment,
                record.created_at,
            ),
        )
        return approval_id

    def add_finding(self, approval_id: str, answer: FindingAnswer, created_at: str) -> None:
        self._conn.execute(
            "INSERT INTO approval_finding (id, created_at, approval_id, review_id, finding_text, "
            "decision, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                self._new_id(),
                created_at,
                approval_id,
                answer.review_id,
                answer.finding_text,
                answer.decision,
                answer.reason,
            ),
        )

    def approvals(self, target_kind: str) -> list[ApprovalRecord]:
        rows = self._conn.execute(
            "SELECT id, stage, target_kind, target_ref, target_hash, decision, invalidated_at "
            "FROM approval WHERE target_kind = ? ORDER BY decided_at, id",
            (target_kind,),
        ).fetchall()
        return [ApprovalRecord(*row) for row in rows]

    def invalidate(self, approval_id: str, invalidated_at: str) -> None:
        self._conn.execute(
            "UPDATE approval SET invalidated_at = ? WHERE id = ? AND invalidated_at IS NULL",
            (invalidated_at, approval_id),
        )

    def add_check_item(
        self, approval_id: str, answer: CheckAnswer, issue_id: str | None, created_at: str
    ) -> None:
        self._conn.execute(
            "INSERT INTO approval_check_item (id, created_at, approval_id, item_no, item_text, "
            "result, comment, created_issue_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (self._new_id(), created_at, approval_id, answer.item_no, answer.item_text,
             answer.result, answer.comment, issue_id),
        )  # fmt: skip


class SqliteRunRepository:
    """실행 기록의 SQLite 구현 (T-14, ERD run·attempt·gate_result·check_result·model_profile)."""

    def __init__(self, conn: sqlite3.Connection, new_id: Callable[[], str] = _new_id) -> None:
        self._conn = conn
        self._new_id = new_id

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def package_id(self, name: str) -> str | None:
        row = self._conn.execute("SELECT id FROM spec_package WHERE name = ?", (name,)).fetchone()
        return None if row is None else str(row[0])

    def run_issues(self, package_id: str) -> list[RunIssue]:
        rows = self._conn.execute(
            "SELECT id, task_key, github_number, title, area, state, retry_count FROM issue "
            "WHERE package_id = ? ORDER BY rowid",
            (package_id,),
        )
        return [RunIssue(*row) for row in rows]

    def dependencies(self, package_id: str) -> dict[str, set[str]]:
        rows = self._conn.execute(
            "SELECT d.issue_id, d.depends_on_id FROM issue_dependency d "
            "JOIN issue i ON i.id = d.issue_id WHERE i.package_id = ?",
            (package_id,),
        )
        deps: dict[str, set[str]] = {}
        for issue_id, depends_on in rows:
            deps.setdefault(str(issue_id), set()).add(str(depends_on))
        return deps

    def backend_approved(self) -> bool:
        """유효한(무효 시각 없는) 최신 backend 결정이 승인인가 (BR-09, BR-14)."""
        row = self._conn.execute(
            "SELECT decision FROM approval WHERE stage = 'backend' AND invalidated_at IS NULL "
            "ORDER BY decided_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        return row is not None and row[0] == "approved"

    def start_run(self, run_key: str, device: str, started_at: str) -> str:
        run_id = self._new_id()
        self._conn.execute(
            "INSERT INTO run (id, created_at, run_key, kind, device, started_at) "
            "VALUES (?, ?, ?, 'run', ?, ?)",
            (run_id, started_at, run_key, device, started_at),
        )
        return run_id

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None:
        self._conn.execute(
            "UPDATE run SET ended_at = ?, verdict = ? WHERE id = ?", (ended_at, verdict, run_id)
        )

    def profile_id(self, profile: ModelProfile, created_at: str) -> str:
        key = (profile.model_hash, profile.quantization, profile.context_length, profile.sampling)
        row = self._conn.execute(
            "SELECT id FROM model_profile WHERE model_hash = ? AND quantization = ? "
            "AND context_length = ? AND sampling = ?",
            key,
        ).fetchone()
        if row is not None:
            return str(row[0])
        profile_id = self._new_id()
        self._conn.execute(
            "INSERT INTO model_profile (id, created_at, name, model_hash, quantization, "
            "context_length, sampling, license, model_card_path) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (profile_id, created_at, profile.name, *key, profile.license, profile.model_card_path),
        )
        return profile_id

    def attempts(self, issue_id: str) -> list[AttemptRow]:
        rows = self._conn.execute(
            "SELECT seq, role, author, outcome, counted, prompt_path FROM attempt "
            "WHERE issue_id = ? ORDER BY seq",
            (issue_id,),
        )
        return [
            AttemptRow(seq, role, author,
                       AttemptClose(outcome, bool(counted)) if outcome else None, prompt)
            for seq, role, author, outcome, counted, prompt in rows
        ]  # fmt: skip

    def add_attempt(self, record: NewAttempt) -> str:
        attempt_id = self._new_id()
        self._conn.execute(
            "INSERT INTO attempt (id, created_at, issue_id, seq, role, author, model_profile_id, "
            "prompt_version, prompt_path, response_path, started_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (attempt_id, record.started_at, record.issue_id, record.seq, record.role,
             record.author, record.model_profile_id, record.prompt_version, record.prompt_path,
             record.response_path, record.started_at),
        )  # fmt: skip
        return attempt_id

    def close_attempt(self, attempt_id: str, close: AttemptClose, ended_at: str) -> None:
        self._conn.execute(
            "UPDATE attempt SET outcome = ?, counted = ?, ended_at = ? WHERE id = ?",
            (close.outcome, int(close.counted), ended_at, attempt_id),
        )

    def add_gate(
        self, run_id: str, attempt_id: str, commit_sha: str, gate: GateOutcome, created_at: str
    ) -> None:
        gate_id = self._new_id()
        self._conn.execute(
            "INSERT INTO gate_result (id, created_at, run_id, attempt_id, gate, commit_sha, "
            "verdict) VALUES (?, ?, ?, ?, 'issue', ?, ?)",
            (gate_id, created_at, run_id, attempt_id, commit_sha,
             "pass" if gate.passed else "fail"),
        )  # fmt: skip
        for c in gate.checks:
            self._conn.execute(
                "INSERT INTO check_result (id, created_at, gate_result_id, check_no, check_name, "
                "tool, tool_version, verdict, metric, output_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (self._new_id(), created_at, gate_id, c.check_no, c.name, c.tool,
                 c.tool_version, c.verdict, c.metric, c.output_path),
            )  # fmt: skip

    def set_issue(self, issue_id: str, state: str, retry_count: int, branch: str | None) -> None:
        self._conn.execute(
            "UPDATE issue SET state = ?, retry_count = ?, branch = coalesce(?, branch) "
            "WHERE id = ?",
            (state, retry_count, branch, issue_id),
        )

    def set_pr(self, issue_id: str, pr_number: int) -> None:
        self._conn.execute("UPDATE issue SET pr_number = ? WHERE id = ?", (pr_number, issue_id))


class SqliteGateRepository:
    """관문 기록의 SQLite 구현 (T-19·T-23, ERD run·gate_result·check_result). gate=backend·e2e."""

    def __init__(self, conn: sqlite3.Connection, new_id: Callable[[], str] = _new_id) -> None:
        self._conn = conn
        self._new_id = new_id

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def start_gate_run(self, run_key: str, device: str, commit_sha: str, started_at: str) -> str:
        run_id = self._new_id()
        self._conn.execute(
            "INSERT INTO run (id, created_at, run_key, kind, device, commit_sha, started_at) "
            "VALUES (?, ?, ?, 'gate', ?, ?, ?)",
            (run_id, started_at, run_key, device, commit_sha, started_at),
        )
        return run_id

    def add_backend_gate(
        self, run_id: str, commit_sha: str, result: BackendChecks, created_at: str
    ) -> str:
        return self._add_gate(run_id, "backend", commit_sha, result.checks, created_at)

    def add_e2e_gate(
        self, run_id: str, commit_sha: str, checks: Sequence[GateCheck], created_at: str
    ) -> str:
        """gate_result(gate=e2e) 와 검사 15(실행)·16 check_result (T-23)."""
        return self._add_gate(run_id, "e2e", commit_sha, checks, created_at)

    def _add_gate(
        self, run_id: str, gate: str, commit_sha: str, checks: Sequence[GateCheck], created_at: str
    ) -> str:
        gate_id = self._new_id()
        verdict = "fail" if any(c.verdict == "fail" for c in checks) else "pass"
        self._conn.execute(
            "INSERT INTO gate_result (id, created_at, run_id, attempt_id, gate, commit_sha, "
            "verdict) VALUES (?, ?, ?, NULL, ?, ?, ?)",
            (gate_id, created_at, run_id, gate, commit_sha, verdict),
        )
        for c in checks:
            self._conn.execute(
                "INSERT INTO check_result (id, created_at, gate_result_id, check_no, check_name, "
                "tool, tool_version, verdict, metric, output_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (self._new_id(), created_at, gate_id, c.check_no, c.name, c.tool,
                 c.tool_version, c.verdict, c.metric, c.output_path),
            )  # fmt: skip
        return gate_id

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None:
        self._conn.execute(
            "UPDATE run SET ended_at = ?, verdict = ? WHERE id = ?", (ended_at, verdict, run_id)
        )

    def latest_backend_gate(self, commit_sha: str) -> tuple[str, str] | None:
        """이 커밋의 가장 최근 마감 관문 (판정, 실행 ID). 없으면 None (sf approve backend)."""
        return self._latest_gate("backend", commit_sha)

    def latest_e2e_gate(self, commit_sha: str) -> tuple[str, str] | None:
        """이 커밋의 가장 최근 E2E 관문 (판정, 실행 ID). 없으면 None (sf approve final, T-24)."""
        return self._latest_gate("e2e", commit_sha)

    def _latest_gate(self, gate: str, commit_sha: str) -> tuple[str, str] | None:
        row = self._conn.execute(
            "SELECT g.verdict, r.run_key FROM gate_result g JOIN run r ON r.id = g.run_id "
            "WHERE g.gate = ? AND g.commit_sha = ? "
            "ORDER BY g.created_at DESC, g.rowid DESC LIMIT 1",
            (gate, commit_sha),
        ).fetchone()
        return None if row is None else (str(row[0]), str(row[1]))


class SqliteBenchRepository:
    """평가 실행 기록의 SQLite 구현 (T-20, ERD run kind=bench)."""

    def __init__(self, conn: sqlite3.Connection, new_id: Callable[[], str] = _new_id) -> None:
        self._conn = conn
        self._new_id = new_id

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def start_bench_run(self, run_key: str, device: str, started_at: str) -> str:
        run_id = self._new_id()
        self._conn.execute(
            "INSERT INTO run (id, created_at, run_key, kind, device, started_at) "
            "VALUES (?, ?, ?, 'bench', ?, ?)",
            (run_id, started_at, run_key, device, started_at),
        )
        return run_id

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None:
        self._conn.execute(
            "UPDATE run SET ended_at = ?, verdict = ? WHERE id = ?", (ended_at, verdict, run_id)
        )


class SqliteReleaseRepository:
    """릴리스 기록의 SQLite 구현 (T-26, ERD run kind=build·release·build_kit·sbom_component)."""

    def __init__(self, conn: sqlite3.Connection, new_id: Callable[[], str] = _new_id) -> None:
        self._conn = conn
        self._new_id = new_id

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def package_id(self, name: str) -> str | None:
        row = self._conn.execute("SELECT id FROM spec_package WHERE name = ?", (name,)).fetchone()
        return None if row is None else str(row[0])

    def final_approvals(self, commit: str) -> list[FinalApprovalRecord]:
        """같은 시각에 든 결정은 넣은 순서(rowid)로 본다."""
        rows = self._conn.execute(
            "SELECT id, approver, decision, invalidated_at, decided_at FROM approval "
            "WHERE stage = 'final' AND target_kind = 'commit' AND target_hash = ? "
            "ORDER BY decided_at, rowid",
            (commit,),
        ).fetchall()
        return [FinalApprovalRecord(*row) for row in rows]

    def valid_backend_approval(self) -> BackendApprovalRecord | None:
        """무효가 아닌 마지막 backend 결정이 승인이면 그 기록 (T-28, BR-14)."""
        row = self._conn.execute(
            "SELECT approver, decided_at, target_ref, decision FROM approval "
            "WHERE stage = 'backend' AND target_kind = 'commit' AND invalidated_at IS NULL "
            "ORDER BY decided_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        if row is None or row[3] != "approved":
            return None
        return BackendApprovalRecord(str(row[0]), str(row[1]), str(row[2]))

    def last_gate_pass(self, gate: str, commit: str) -> GatePass | None:
        """이 커밋에서 통과한 마지막 관문과 그 검사들 (T-28)."""
        row = self._conn.execute(
            "SELECT g.id, r.run_key, coalesce(r.ended_at, g.created_at) FROM gate_result g "
            "JOIN run r ON r.id = g.run_id "
            "WHERE g.gate = ? AND g.commit_sha = ? AND g.verdict = 'pass' "
            "ORDER BY g.created_at DESC, g.rowid DESC LIMIT 1",
            (gate, commit),
        ).fetchone()
        if row is None:
            return None
        checks = self._conn.execute(
            "SELECT check_no, check_name, verdict FROM check_result WHERE gate_result_id = ? "
            "ORDER BY check_no",
            (row[0],),
        ).fetchall()
        return GatePass(gate, str(row[1]), commit, str(row[2]),
                        tuple((int(no), str(name), str(v)) for no, name, v in checks))  # fmt: skip

    def release_exists(self, package_id: str, version: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM release WHERE package_id = ? AND version = ?", (package_id, version)
        ).fetchone()
        return row is not None

    def start_build_run(self, run_key: str, device: str, commit: str, started_at: str) -> str:
        run_id = self._new_id()
        self._conn.execute(
            "INSERT INTO run (id, created_at, run_key, kind, device, commit_sha, started_at) "
            "VALUES (?, ?, ?, 'build', ?, ?, ?)",
            (run_id, started_at, run_key, device, commit, started_at),
        )
        return run_id

    def finish_run(self, run_id: str, ended_at: str, verdict: str) -> None:
        self._conn.execute(
            "UPDATE run SET ended_at = ?, verdict = ? WHERE id = ?", (ended_at, verdict, run_id)
        )

    def add_kit(self, kit: NewKit, components: tuple[Component, ...], created_at: str) -> str:
        release_id, kit_id = self._new_id(), self._new_id()
        self._conn.execute(
            "INSERT INTO release (id, created_at, package_id, version, commit_sha, "
            "final_approval_id, status) VALUES (?, ?, ?, ?, ?, ?, 'kit_created')",
            (release_id, created_at, kit.package_id, kit.version, kit.commit,
             kit.final_approval_id),
        )  # fmt: skip
        self._conn.execute(
            "INSERT INTO build_kit (id, created_at, release_id, path, sha256, python_version, "
            "wheel_count) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (kit_id, created_at, release_id, kit.path, kit.sha256, kit.python, kit.wheel_count),
        )
        for c in components:
            self._conn.execute(
                "INSERT INTO sbom_component (id, created_at, build_kit_id, name, version, license, "
                "source, verdict) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (self._new_id(), created_at, kit_id, c.name, c.version, c.license, c.source,
                 c.verdict),
            )  # fmt: skip
        return kit_id

    def kit_by_sha(self, package_id: str, sha256: str) -> KitRecord | None:
        row = self._conn.execute(
            "SELECT k.id, k.path, r.id, r.version, r.commit_sha, r.status FROM build_kit k "
            "JOIN release r ON r.id = k.release_id WHERE r.package_id = ? AND k.sha256 = ? "
            "ORDER BY k.created_at DESC, k.rowid DESC LIMIT 1",
            (package_id, sha256),
        ).fetchone()
        return None if row is None else KitRecord(*(str(v) for v in row))

    def build_verdicts(self, kit_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT gate_verdict FROM build_result WHERE build_kit_id = ? "
            "ORDER BY imported_at, rowid",
            (kit_id,),
        ).fetchall()
        return [str(r[0]) for r in rows]

    def add_build_import(self, record: BuildImport) -> str:
        """T-27·T-28: 가져온 빌드 결과 한 건 (7-cli-spec §5 빌드 결과 가져오기)."""
        result, now = record.result, record.imported_at
        commit = record.kit.commit if result.commit is None else result.commit
        run_id, gate_id, result_id = self._new_id(), self._new_id(), self._new_id()
        self._conn.execute(
            "INSERT INTO run (id, created_at, run_key, kind, device, commit_sha, started_at, "
            "ended_at, verdict) VALUES (?, ?, ?, 'build', ?, ?, ?, ?, ?)",
            (run_id, now, record.run_key, record.device, commit, record.started_at, now,
             result.verdict),
        )  # fmt: skip
        self._conn.execute(
            "INSERT INTO build_result (id, created_at, build_kit_id, built_at, device, "
            "package_sha256, gate_verdict, smoke_verdict, imported_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (result_id, now, record.kit.id, result.built_at, result.memo, result.package_sha256,
             result.verdict, record.smoke, now),
        )  # fmt: skip
        self._conn.execute(
            "INSERT INTO gate_result (id, created_at, run_id, attempt_id, gate, commit_sha, "
            "verdict) VALUES (?, ?, ?, NULL, 'build', ?, ?)",
            (gate_id, now, run_id, commit, result.verdict),
        )
        for c in result.checks:
            if c.verdict == "skipped":
                continue
            self._conn.execute(
                "INSERT INTO check_result (id, created_at, gate_result_id, check_no, check_name, "
                "tool, tool_version, verdict, metric, output_path) "
                "VALUES (?, ?, ?, ?, ?, 'build.ps1', ?, ?, ?, ?)",
                (self._new_id(), now, gate_id, c.no, c.name, BUILD_RESULT_SCHEMA, c.verdict,
                 c.note or None, record.output_path),
            )  # fmt: skip
        if result.verdict == "pass":
            self._conn.execute(
                "INSERT INTO release_bundle (id, created_at, release_id, build_result_id, path, "
                "sha256) VALUES (?, ?, ?, ?, ?, ?)",
                (self._new_id(), now, record.kit.release_id, result_id, result.bundle,
                 result.bundle_sha256),
            )  # fmt: skip
        self._conn.execute(
            "UPDATE release SET status = ? WHERE id = ?", (record.status, record.kit.release_id)
        )
        return result_id


class SqliteIssueDetailRepository:
    """이슈 상세 조회의 SQLite 구현 (T-32, AC-14.2)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def package_id(self, name: str) -> str | None:
        row = self._conn.execute("SELECT id FROM spec_package WHERE name = ?", (name,)).fetchone()
        return None if row is None else str(row[0])

    def detail_issues(self, package_id: str) -> list[DetailIssue]:
        rows = self._conn.execute(
            "SELECT id, task_key, github_number, title, area, state, branch FROM issue "
            "WHERE package_id = ? ORDER BY rowid",
            (package_id,),
        )
        return [DetailIssue(*row) for row in rows]

    def dependents(self, issue_id: str) -> list[DetailIssue]:
        rows = self._conn.execute(
            "SELECT i.id, i.task_key, i.github_number, i.title, i.area, i.state, i.branch "
            "FROM issue i JOIN issue_dependency d ON d.issue_id = i.id WHERE d.depends_on_id = ? "
            "ORDER BY i.rowid",
            (issue_id,),
        )
        return [DetailIssue(*row) for row in rows]

    def attempt_traces(self, issue_id: str) -> list[AttemptTrace]:
        rows = self._conn.execute(
            "SELECT id, seq, role, author, outcome, prompt_path FROM attempt "
            "WHERE issue_id = ? ORDER BY seq",
            (issue_id,),
        ).fetchall()
        return [
            AttemptTrace(seq, role, author, outcome, prompt, self._failed(str(attempt_id)))
            for attempt_id, seq, role, author, outcome, prompt in rows
        ]

    def attempt_times(self, package_id: str) -> list[AttemptTime]:
        rows = self._conn.execute(
            "SELECT a.issue_id, a.author, a.prompt_version, a.started_at, a.ended_at "
            "FROM attempt a JOIN issue i ON i.id = a.issue_id WHERE i.package_id = ?",
            (package_id,),
        )
        return [AttemptTime(*row) for row in rows]

    def _failed(self, attempt_id: str) -> tuple[FailedCheck, ...]:
        rows = self._conn.execute(
            "SELECT c.check_no, c.check_name, c.metric FROM check_result c "
            "JOIN gate_result g ON g.id = c.gate_result_id "
            "WHERE g.attempt_id = ? AND c.verdict = 'fail' ORDER BY g.rowid, c.check_no",
            (attempt_id,),
        )
        return tuple(FailedCheck(*row) for row in rows)
