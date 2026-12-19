"""core 유스케이스: 엑셀 가져오기 미리보기·반영, 백업 (T-17, F-16, AC-15.7, AC-16.1~16.8).

관련: BR-25(반영 전 백업), BR-26(양식 버전), BR-27(미리보기 후 한 번만 반영), ERD §5.3·§6.
domain·models 만 import 한다. 파일·시계·설정·백업 함수는 인자로 받는다(의존성 역전).
"""

import hashlib
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from django.db import connection, transaction

from apps.core.domain import (
    IMPORT_SOURCE_PREFIX,
    ROW_ERROR_KEY,
    BusinessRuleViolation,
    ExcelForm,
    SheetData,
    SheetRow,
)
from apps.core.models import Backup, BaseRecord, ImportIssue, ImportLog

BACKUP_KEEP = 10
RESOLUTION_FILE = "file"
VERSION_REJECT = "파일의 row_version 이 DB 보다 크거나 없습니다."


class RowKind(StrEnum):
    """가져온 행 분류 (T-17, AC-16.2~16.4)."""

    ADD = "add"
    UPDATE = "update"
    UNCHANGED = "unchanged"
    CONFLICT = "conflict"
    REJECTED = "rejected"


class _Rollback(Exception):
    """미리보기 검사 뒤 savepoint 를 되돌리는 신호 (T-17, AC-16.3)."""


def _classify(form: ExcelForm, row: SheetRow) -> tuple[RowKind, BaseRecord | None]:
    """row_version 으로 행을 추가·갱신·충돌·거부로 나눈다 (T-17, AC-16.3, AC-16.4).

    버전도 값도 같은 행은 변화 없음이다. 반영하면 row_version 만 올라 다른 PC 와 충돌한다.
    """
    if ROW_ERROR_KEY in row.values:
        return RowKind.REJECTED, None
    current = None
    if row.record_id is not None:
        current = form.model._default_manager.filter(id=row.record_id).first()
    if current is None:
        return RowKind.ADD, None
    if row.row_version is None or row.row_version > current.row_version:
        return RowKind.REJECTED, current
    if row.row_version < current.row_version:
        return RowKind.CONFLICT, current
    if all(column.holds(current, row.values[column.field]) for column in form.columns):
        return RowKind.UNCHANGED, current
    return RowKind.UPDATE, current


def _target(form: ExcelForm, row: SheetRow, current: BaseRecord | None) -> BaseRecord:
    """반영할 인스턴스: 기존 행 또는 새 행 (T-17, AC-16.1)."""
    if current is not None:
        return current
    return form.model(id=row.record_id or uuid.uuid4())


def _check_rules(
    form: ExcelForm, instance: BaseRecord, values: dict[str, object]
) -> BusinessRuleViolation | None:
    """쓰기 함수를 savepoint 안에서 불러 BR 을 검사하고 되돌린다 (T-17, AC-16.2).

    위반이면 그 도메인 예외, 통과면 None.
    """
    try:
        with transaction.atomic():
            form.write(instance, dict(values))
            raise _Rollback
    except _Rollback:
        return None
    except BusinessRuleViolation as error:
        return error


def _issue(log: ImportLog, row: SheetRow, kind: str, br_id: str, message: str) -> None:
    """거부·충돌 행을 기록한다 (T-17, AC-16.2, AC-16.4)."""
    ImportIssue.objects.create(
        import_log=log,
        row_number=row.row_number,
        record_id=row.record_id,
        kind=kind,
        br_id=br_id,
        message=message,
    )


def _preview_row(form: ExcelForm, log: ImportLog, row: SheetRow) -> RowKind:
    """한 행을 분류하고 거부·충돌이면 이슈를 남긴다 (T-17, AC-16.2~16.4)."""
    kind, current = _classify(form, row)
    if kind is RowKind.REJECTED:
        reason = str(row.values.get(ROW_ERROR_KEY, VERSION_REJECT))
        _issue(log, row, ImportIssue.Kind.REJECTED, "", reason)
    elif kind is RowKind.CONFLICT:
        _issue(log, row, ImportIssue.Kind.CONFLICT, "", "파일과 DB 양쪽에서 고친 행입니다.")
    elif kind is not RowKind.UNCHANGED:
        found = _check_rules(form, _target(form, row, current), row.values)
        if found is not None:
            _issue(log, row, ImportIssue.Kind.REJECTED, found.br_id, found.message)
            return RowKind.REJECTED
    return kind


@transaction.atomic
def preview_import(form: ExcelForm, sheet: SheetData, file_name: str) -> ImportLog:
    """가져올 파일을 검증만 하고 미리보기 기록을 만든다 (T-17, API-C06, AC-16.2~16.5).

    변화 없음 행 수는 rows_total 에서 나머지 네 수를 뺀 값이다.
    """
    log = ImportLog.objects.create(
        status=ImportLog.Status.PREVIEW,
        file_name=file_name,
        form_name=sheet.form_name,
        form_version=sheet.form_version,
        source_pc=sheet.source_pc,
    )
    kinds = [_preview_row(form, log, row) for row in sheet.rows]
    log.rows_total = len(kinds)
    log.rows_added = kinds.count(RowKind.ADD)
    log.rows_updated = kinds.count(RowKind.UPDATE)
    log.rows_rejected = kinds.count(RowKind.REJECTED)
    log.rows_conflict = kinds.count(RowKind.CONFLICT)
    log.save()
    return log


def _apply_row(form: ExcelForm, row: SheetRow, choice: str, source: str) -> None:
    """한 행을 반영한다. 충돌은 file 선택일 때만, BR 위반은 건너뜀 (T-17, AC-16.4, AC-16.8)."""
    kind, current = _classify(form, row)
    if kind in (RowKind.REJECTED, RowKind.UNCHANGED):
        return
    if kind is RowKind.CONFLICT and choice != RESOLUTION_FILE:
        return
    instance = _target(form, row, current)
    if current is not None:
        instance.row_version = current.row_version + 1
    instance.updated_source = source
    try:
        with transaction.atomic():
            form.write(instance, dict(row.values))
    except BusinessRuleViolation:
        return


def apply_import(
    log: ImportLog,
    form: ExcelForm,
    sheet: SheetData,
    resolutions: Mapping[int, str],
    backup: Callable[[str], Backup],
) -> ImportLog:
    """미리보기한 파일을 백업 뒤 한 트랜잭션으로 반영한다 (T-17, API-C07, BR-25, BR-27).

    관련: AC-16.4(충돌 선택, 기본 mine), AC-16.6(반영 전 백업), AC-16.8(updated_source).
    """
    if log.status != ImportLog.Status.PREVIEW:
        raise BusinessRuleViolation("BR-27", "미리보기 상태의 가져오기만 반영할 수 있습니다.")
    log.backup_name = backup(Backup.Reason.IMPORT).file_name
    source = IMPORT_SOURCE_PREFIX + log.file_name
    with transaction.atomic():
        for row in sheet.rows:
            _apply_row(form, row, resolutions.get(row.row_number, "mine"), source)
        for issue in log.issues.filter(kind=ImportIssue.Kind.CONFLICT):
            issue.resolution = resolutions.get(issue.row_number, "mine")
            issue.save(update_fields=["resolution"])
        log.status = ImportLog.Status.APPLIED
        log.save()
    return log


def _sha256(path: Path) -> str:
    """파일의 SHA-256 (T-17, ERD §6 core_backup.sha256)."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _prune_backups(folder: Path) -> None:
    """최근 BACKUP_KEEP 개만 남기고 오래된 백업 파일·행을 지운다 (T-17, AC-15.7)."""
    old = Backup.objects.order_by("-created_at", "-file_name")[BACKUP_KEEP:]
    for item in list(old):
        (folder / item.file_name).unlink(missing_ok=True)
        item.delete()


def create_backup(reason: str, data_dir: Path, app_version: str, now: datetime) -> Backup:
    """현재 SQLite DB 를 온라인 백업하고 기록한다 (T-17, BR-25, AC-15.7, AC-16.6, ERD §5.3)."""
    folder = data_dir / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"db_{app_version}_{now:%Y%m%d%H%M%S%f}.sqlite3"
    path = folder / name
    connection.ensure_connection()
    # sqlite3 의 backup() 은 같은 연결에 열린 쓰기 트랜잭션이 있으면 끝나지 않으므로
    # 연결이 보는 DB 전체를 serialize() 로 떠서 쓴다(온라인 백업, ERD §5.3).
    path.write_bytes(connection.connection.serialize())
    item = Backup.objects.create(
        file_name=name,
        reason=reason,
        app_version=app_version,
        size_bytes=path.stat().st_size,
        sha256=_sha256(path),
    )
    _prune_backups(folder)
    return item
