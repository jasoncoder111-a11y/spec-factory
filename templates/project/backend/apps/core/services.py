"""core 유스케이스: 엑셀 가져오기, 백업·되돌리기, 앱 정보 (T-17, T-21, F-15~F-17, AC-15.7).

관련: BR-25(반영 전 백업), BR-26(양식 버전), BR-27(미리보기 후 한 번만 반영), ERD §5.3·§6.
domain·models 만 import 한다. 파일·시계·설정·백업 함수는 인자로 받는다(의존성 역전).
"""

import contextlib
import hashlib
import shutil
import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Collection, Mapping
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.db.migrations.recorder import MigrationRecorder

from apps.core.domain import (
    IMPORT_SOURCE_PREFIX,
    MAX_ROW_VERSION,
    ROW_ERROR_KEY,
    BackupFailed,
    BusinessRuleViolation,
    ConflictChanged,
    ConflictChoices,
    ExcelForm,
    RestoreFailed,
    RestoreIncomplete,
    SheetData,
    SheetRow,
    edited_on_both_sides,
    next_row_version,
)
from apps.core.models import AppInfo, Backup, BaseRecord, ImportIssue, ImportLog

BACKUP_KEEP = 10
RESOLUTION_FILE = "file"
VERSION_REJECT = "파일의 row_version 이 없거나 너무 큽니다."
ALREADY_APPLIED = "미리보기 상태의 가져오기만 반영할 수 있습니다."
BOTH_EDITED = "파일과 DB 양쪽에서 고친 행입니다."
FILE_NEWER = "파일의 row_version 이 DB 보다 큽니다. 어느 쪽 값을 쓸지 고르세요."


class RowKind(StrEnum):
    """가져온 행 분류 (T-17, AC-16.2~16.4)."""

    ADD = "add"
    UPDATE = "update"
    UNCHANGED = "unchanged"
    CONFLICT = "conflict"
    REJECTED = "rejected"


class _Rollback(Exception):
    """미리보기 검사 뒤 savepoint 를 되돌리는 신호 (T-17, AC-16.3)."""


def _received_sources(sheet: SheetData) -> frozenset[str]:
    """파일과 같은 PC 에서만 받은 updated_source 값들 (T-21, AC-16.4).

    파일명에는 날짜까지만 있어 다른 PC 의 파일과 이름이 같을 수 있다. 그 이름으로 반영한 기록이
    하나라도 다른 PC 것이면 뺀다. 행을 바꾸기 전에 한 번만 구해 모든 행에 쓴다.
    """
    if not sheet.source_pc:
        return frozenset()
    logs = ImportLog.objects.filter(
        form_name=sheet.form_name, status=ImportLog.Status.APPLIED
    ).values_list("file_name", "source_pc")
    others = {name for name, pc in logs if pc != sheet.source_pc}
    return frozenset(IMPORT_SOURCE_PREFIX + name for name, _ in logs if name not in others)


def _classify(
    form: ExcelForm, row: SheetRow, received: Collection[str]
) -> tuple[RowKind, BaseRecord | None]:
    """행을 추가·갱신·변화 없음·충돌·거부로 나눈다 (T-17, T-21, AC-16.3, AC-16.4).

    값이 같고 파일의 버전이 낮지 않으면 변화 없음이다. 반영하면 row_version 만 올라 다른 PC 와
    충돌한다. 파일의 버전이 더 크면 다른 PC 가 더 고친 행이므로 충돌로 묻는다.
    버전만 같고 값이 다르면 updated_at 과 받은 PC 로 양쪽 수정인지 가린다.
    """
    if ROW_ERROR_KEY in row.values:
        return RowKind.REJECTED, None
    if row.row_version is not None and row.row_version >= MAX_ROW_VERSION:
        return RowKind.REJECTED, None
    current = None
    if row.record_id is not None:
        current = form.model._default_manager.filter(id=row.record_id).first()
    if current is None:
        return RowKind.ADD, None
    if row.row_version is None:
        return RowKind.REJECTED, current
    if row.row_version < current.row_version:
        return RowKind.CONFLICT, current
    if all(column.holds(current, row.values[column.field]) for column in form.columns):
        return RowKind.UNCHANGED, current
    if row.row_version > current.row_version:
        return RowKind.CONFLICT, current
    if edited_on_both_sides(row, current, received):
        return RowKind.CONFLICT, current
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


def _preview_row(
    form: ExcelForm, log: ImportLog, row: SheetRow, received: Collection[str]
) -> RowKind:
    """한 행을 분류하고 거부·충돌이면 이슈를 남긴다 (T-17, AC-16.2~16.4)."""
    kind, current = _classify(form, row, received)
    if kind is RowKind.REJECTED:
        reason = str(row.values.get(ROW_ERROR_KEY, VERSION_REJECT))
        _issue(log, row, ImportIssue.Kind.REJECTED, "", reason)
    elif kind is RowKind.CONFLICT:
        newer = current is not None and (row.row_version or 0) > current.row_version
        _issue(log, row, ImportIssue.Kind.CONFLICT, "", FILE_NEWER if newer else BOTH_EDITED)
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
    received = _received_sources(sheet)
    kinds = [_preview_row(form, log, row, received) for row in sheet.rows]
    log.rows_total = len(kinds)
    log.rows_added = kinds.count(RowKind.ADD)
    log.rows_updated = kinds.count(RowKind.UPDATE)
    log.rows_rejected = kinds.count(RowKind.REJECTED)
    log.rows_conflict = kinds.count(RowKind.CONFLICT)
    log.save()
    return log


def _apply_row(
    form: ExcelForm, row: SheetRow, choice: str, source: str, received: Collection[str]
) -> None:
    """한 행을 반영한다. 충돌은 file 선택일 때만, BR 위반은 건너뜀 (T-17, AC-16.4, AC-16.8).

    업무 앱의 쓰기 함수가 버전을 스스로 매겨도 되도록 row_version 은 쓴 뒤에 여기서 정한다.
    """
    kind, current = _classify(form, row, received)
    if kind in (RowKind.REJECTED, RowKind.UNCHANGED):
        return
    if kind is RowKind.CONFLICT and choice != RESOLUTION_FILE:
        return
    instance = _target(form, row, current)
    version = next_row_version(row.row_version, current)
    instance.row_version = version
    instance.updated_source = source
    try:
        with transaction.atomic():
            form.write(instance, dict(row.values))
            form.model._default_manager.filter(id=instance.id).update(row_version=version)
    except BusinessRuleViolation:
        return


def _ensure_preview(log: ImportLog) -> None:
    """지금 DB 에서 아직 미리보기인지 본다 (T-17, BR-27)."""
    if not ImportLog.objects.filter(pk=log.pk, status=ImportLog.Status.PREVIEW).exists():
        raise BusinessRuleViolation("BR-27", ALREADY_APPLIED)


def _claim(log: ImportLog) -> None:
    """트랜잭션의 첫 문장으로 반영을 선점한다. 겹친 요청은 하나만 통과한다 (T-17, BR-27)."""
    waiting = ImportLog.objects.filter(pk=log.pk, status=ImportLog.Status.PREVIEW)
    if not waiting.update(status=ImportLog.Status.APPLIED):
        raise BusinessRuleViolation("BR-27", ALREADY_APPLIED)


def _ensure_seen(form: ExcelForm, sheet: SheetData, choices: ConflictChoices) -> None:
    """파일 값을 고른 행이 화면에서 본 버전 그대로인지 확인한다 (T-17, AC-16.4)."""
    changed = []
    for row in sheet.rows:
        number = row.row_number
        if choices.pick(number) != RESOLUTION_FILE or number not in choices.seen:
            continue
        if row.record_id is None:  # 충돌 행에는 늘 id 가 있다
            continue
        found = form.model._default_manager.filter(id=row.record_id)
        if found.values_list("row_version", flat=True).first() != choices.seen[number]:
            changed.append(number)
    if changed:
        raise ConflictChanged(tuple(changed))


def apply_import(
    log: ImportLog,
    form: ExcelForm,
    sheet: SheetData,
    choices: ConflictChoices,
    backup: Callable[[str], Backup],
) -> ImportLog:
    """미리보기한 파일을 백업 뒤 한 트랜잭션으로 반영한다 (T-17, API-C07, BR-25, BR-27).

    관련: AC-16.4(충돌 선택, 기본 mine), AC-16.6(반영 전 백업), AC-16.8(updated_source).
    백업하는 사이에도 값이 바뀔 수 있어 상태와 본 버전을 백업 전과 트랜잭션 안에서 확인한다.
    """
    _ensure_preview(log)
    _ensure_seen(form, sheet, choices)
    log.backup_name = backup(Backup.Reason.IMPORT).file_name
    source = IMPORT_SOURCE_PREFIX + log.file_name
    with transaction.atomic():
        _claim(log)
        _ensure_seen(form, sheet, choices)
        received = _received_sources(sheet)
        for row in sheet.rows:
            _apply_row(form, row, choices.pick(row.row_number), source, received)
        for issue in log.issues.filter(kind=ImportIssue.Kind.CONFLICT):
            issue.resolution = choices.pick(issue.row_number)
            issue.save(update_fields=["resolution"])
        log.status = ImportLog.Status.APPLIED
        log.save()
    return log


def _sha256(path: Path) -> str:
    """파일의 SHA-256 (T-17, ERD §6 core_backup.sha256)."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _prune_backups(folder: Path) -> None:
    """최근 BACKUP_KEEP 개만 남기고 오래된 백업 파일·행을 지운다 (T-17, AC-15.7).

    윈도에서 열려 있는 파일은 지울 수 없다. 행도 남겨 다음 백업 때 다시 지운다.
    """
    old = Backup.objects.order_by("-created_at", "-file_name")[BACKUP_KEEP:]
    for item in list(old):
        try:
            (folder / item.file_name).unlink(missing_ok=True)
        except OSError:
            continue
        item.delete()


def create_backup(reason: str, data_dir: Path, app_version: str, now: datetime) -> Backup:
    """현재 SQLite DB 를 온라인 백업하고 기록한다 (T-17, BR-25, AC-15.7, AC-16.6, ERD §5.3).

    디스크 부족·권한 문제로 쓰지 못하면 쓰다 만 파일을 지우고 BackupFailed 를 낸다.
    """
    folder = data_dir / "backups"
    path = folder / f"db_{app_version}_{now:%Y%m%d%H%M%S%f}.sqlite3"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        item = _write_backup(path, reason, app_version)
    except (OSError, DatabaseError) as error:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
        raise BackupFailed(
            "백업 파일을 만들지 못했습니다. 디스크 여유 공간과 데이터 폴더를 확인하세요."
        ) from error
    _prune_backups(folder)
    return item


def _write_backup(path: Path, reason: str, app_version: str) -> Backup:
    """DB 를 path 에 쓰고 목록에 적는다 (T-17, ERD §5.3)."""
    connection.ensure_connection()
    # sqlite3 의 backup() 은 같은 연결에 열린 쓰기 트랜잭션이 있으면 끝나지 않으므로
    # 연결이 보는 DB 전체를 serialize() 로 떠서 쓴다(온라인 백업, ERD §5.3).
    path.write_bytes(connection.connection.serialize())
    return Backup.objects.create(
        file_name=path.name,
        reason=reason,
        app_version=app_version,
        size_bytes=path.stat().st_size,
        sha256=_sha256(path),
    )


def _load_database(path: Path) -> None:
    """백업 파일의 내용을 지금 DB 에 덮어쓴다 (T-21, ERD §5.3 온라인 백업)."""
    connection.ensure_connection()
    source = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        source.backup(connection.connection)
    finally:
        source.close()


@transaction.atomic
def _keep_history(history: list[Backup]) -> None:
    """백업 목록은 되돌리지 않는다. 되돌리기 전 백업도 목록에 남아야 한다 (T-21, AC-15.7)."""
    Backup.objects.all().delete()
    for item in history:
        # raw 저장이라 created_at 이 지금 시각으로 바뀌지 않는다.
        item.save_base(raw=True, force_insert=True)


def restore_backup(item: Backup, data_dir: Path, app_version: str, now: datetime) -> Backup:
    """지금 상태를 백업한 뒤 item 으로 되돌린다 (T-21, API-C05, BR-25, AC-15.7).

    돌려주는 값은 되돌리기 전에 만든 백업이다. 옛 버전 백업이면 마이그레이션까지 적용한다.
    실패하면 지금 데이터를 그대로 두고 RestoreFailed 를 낸다.
    """
    folder = data_dir / "backups"
    path = folder / item.file_name
    if not path.is_file() or _sha256(path) != item.sha256:
        raise RestoreFailed("백업 파일이 없거나 손상되었습니다.")
    try:
        with tempfile.TemporaryDirectory(dir=data_dir, ignore_cleanup_errors=True) as temp:
            # 아래 백업이 10개 제한으로 이 파일을 지울 수 있어 먼저 복사해 둔다.
            target = Path(shutil.copy2(path, temp))
            before = create_backup(Backup.Reason.RESTORE, data_dir, app_version, now)
            _replace_database(target, folder / before.file_name)
    except BackupFailed as error:
        raise RestoreFailed(
            f"지금 상태를 먼저 백업하지 못해 되돌리지 않았습니다. {error}"
        ) from error
    except OSError as error:
        raise RestoreFailed("백업 파일을 복사하지 못해 되돌리지 않았습니다.") from error
    return before


def _replace_database(target: Path, before: Path) -> None:
    """DB 를 target 으로 바꾼다. 실패하면 before 로 돌아온다 (T-21, AC-15.7)."""
    history = list(Backup.objects.all())
    try:
        _load_database(target)
        call_command("migrate", interactive=False, verbosity=0)
        _keep_history(history)
    except Exception as error:
        try:
            _load_database(before)
            _keep_history(history)
        except Exception as second:
            raise RestoreIncomplete(
                "되돌리다 실패했고 원래 데이터로도 돌아오지 못했습니다. 앱을 끄고 "
                f"backups 폴더의 {before.name} 파일을 보관한 뒤 담당자에게 알리세요."
            ) from second
        raise RestoreFailed("되돌리지 못했습니다. 지금 데이터는 그대로입니다.") from error


def sync_app_info(build: Mapping[str, str | int], now: datetime) -> AppInfo:
    """앱 정보 행을 지금 실행 중인 앱에 맞춘다 (T-21, API-C01, AC-17.4).

    build 는 설정에서 온 app_version·commit_sha·bundle_sha256·form_version 이다.
    schema_version 은 적용된 마이그레이션 수다. 설치 시각은 처음 값을 지킨다.
    """
    info = AppInfo.objects.first() or AppInfo(installed_at=now)
    applied = len(MigrationRecorder(connection).applied_migrations())
    values = {**build, "schema_version": applied}
    if info._state.adding or any(getattr(info, key) != value for key, value in values.items()):
        for key, value in values.items():
            setattr(info, key, value)
        info.save()
    return info
