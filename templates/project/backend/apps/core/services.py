"""core 유스케이스: 엑셀 가져오기, 백업·되돌리기, 앱 정보 (T-17, T-21, F-15~F-17, AC-15.7).

관련: BR-25(반영 전 백업), BR-26(양식 버전), BR-27(미리보기 후 한 번만 반영), ERD §5.3·§6.
domain·models 만 import 한다. 파일·시계·설정·백업 함수는 인자로 받는다(의존성 역전).
"""

import contextlib
import hashlib
import os
import shutil
import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Collection, Mapping
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from django.core.management import call_command
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connection, connections, transaction
from django.db.migrations.loader import MigrationLoader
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
    PcIdentity,
    RestoreFailed,
    RestoreIncomplete,
    SheetData,
    SheetRow,
    as_install_id,
    edited_on_both_sides,
    next_row_version,
)
from apps.core.models import AppInfo, Backup, BaseRecord, ImportIssue, ImportLog

BACKUP_KEEP = 10
INSTALL_ID_FILE = "install_id"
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

    G2-01 K-07: PC 는 설치 ID 로 가린다. 설치 ID 를 모르는 파일(옛 파일)이면 받은 행이 없다.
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


class _Found(NamedTuple):
    """미리보기에서 찾은 거부·충돌 사유. savepoint 를 되돌린 뒤 기록한다 (B20261221084755-03)."""

    kind: str
    br_id: str
    message: str


def _write_row(
    form: ExcelForm, row: SheetRow, current: BaseRecord | None, source: str
) -> BusinessRuleViolation | None:
    """한 행을 쓰기 함수로 쓴다. 행마다 savepoint 라 위반한 행만 되돌린다 (T-17, AC-16.8).

    업무 앱의 쓰기 함수가 버전을 스스로 매겨도 되도록 row_version 은 쓴 뒤에 여기서 정한다.
    B20261221084755-03 A04-01: 미리보기와 반영이 같은 함수로 써서 같은 결과를 낸다.
    위반이면 그 도메인 예외, 통과면 None.
    """
    instance = _target(form, row, current)
    version = next_row_version(row.row_version, current)
    instance.row_version = version
    instance.updated_source = source
    try:
        with transaction.atomic():
            form.write(instance, dict(row.values))
            form.model._default_manager.filter(id=instance.id).update(row_version=version)
    except BusinessRuleViolation as error:
        return error
    return None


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
    form: ExcelForm, row: SheetRow, received: Collection[str], source: str
) -> tuple[RowKind, _Found | None]:
    """한 행을 분류하고 거부·충돌이면 사유를 돌려준다 (T-17, AC-16.2~16.4).

    B20261221084755-03 A04-01: 통과한 행은 바깥 savepoint 안에 써 둬 뒤 행이 그 결과를 본다.
    """
    kind, current = _classify(form, row, received)
    if kind is RowKind.REJECTED:
        reason = str(row.values.get(ROW_ERROR_KEY, VERSION_REJECT))
        return kind, _Found(ImportIssue.Kind.REJECTED, "", reason)
    if kind is RowKind.CONFLICT:
        newer = current is not None and (row.row_version or 0) > current.row_version
        return kind, _Found(ImportIssue.Kind.CONFLICT, "", FILE_NEWER if newer else BOTH_EDITED)
    if kind is RowKind.UNCHANGED:
        return kind, None
    found = _write_row(form, row, current, source)
    if found is not None:
        return RowKind.REJECTED, _Found(ImportIssue.Kind.REJECTED, found.br_id, found.message)
    return kind, None


def _preview_rows(
    form: ExcelForm, sheet: SheetData, source: str
) -> list[tuple[RowKind, _Found | None]]:
    """모든 행을 savepoint 하나 안에서 반영해 보고 끝에 통째로 되돌린다 (B20261221084755-03).

    A04-01: 행마다 되돌리면 같은 파일의 앞 행이 넣은 키를 뒤 행이 보지 못해 중복이 통과했다.
    반영(apply_import)처럼 차례로 쓰므로 뒤 행은 앞 행의 결과를 보고 같은 BR 로 거부된다.
    사유는 메모리에 모아 두고, 되돌린 뒤에 호출한 쪽이 기록한다.
    """
    results: list[tuple[RowKind, _Found | None]] = []
    with contextlib.suppress(_Rollback), transaction.atomic():
        received = _received_sources(sheet)
        results = [_preview_row(form, row, received, source) for row in sheet.rows]
        raise _Rollback
    return results


@transaction.atomic
def preview_import(form: ExcelForm, sheet: SheetData, file_name: str) -> ImportLog:
    """가져올 파일을 검증만 하고 미리보기 기록을 만든다 (T-17, API-C06, AC-16.2~16.5).

    변화 없음 행 수는 rows_total 에서 나머지 네 수를 뺀 값이다.
    B20261221084755-03 A04-01: 행 검사는 _preview_rows 가 savepoint 하나로 하고 되돌린다.
    """
    log = ImportLog.objects.create(
        status=ImportLog.Status.PREVIEW,
        file_name=file_name,
        form_name=sheet.form_name,
        form_version=sheet.form_version,
        source_pc=sheet.source_pc,
    )
    results = _preview_rows(form, sheet, IMPORT_SOURCE_PREFIX + file_name)
    for row, (_, found) in zip(sheet.rows, results, strict=True):
        if found is not None:
            _issue(log, row, found.kind, found.br_id, found.message)
    kinds = [kind for kind, _ in results]
    log.rows_total = len(kinds)
    log.rows_added = kinds.count(RowKind.ADD)
    log.rows_updated = kinds.count(RowKind.UPDATE)
    log.rows_rejected = kinds.count(RowKind.REJECTED)
    log.rows_conflict = kinds.count(RowKind.CONFLICT)
    log.save()
    return log


def _apply_row(
    form: ExcelForm, row: SheetRow, choice: str, source: str, received: Collection[str]
) -> tuple[RowKind, BusinessRuleViolation | None]:
    """한 행을 반영한다. 충돌은 file 선택일 때만 쓴다 (T-17, AC-16.4, AC-16.8).

    B20261221084755-03 A04-01: BR 위반을 버리지 않고 분류와 함께 돌려줘 거부로 기록하게 한다.
    """
    kind, current = _classify(form, row, received)
    if kind in (RowKind.REJECTED, RowKind.UNCHANGED):
        return kind, None
    if kind is RowKind.CONFLICT and choice != RESOLUTION_FILE:
        return kind, None
    return kind, _write_row(form, row, current, source)


_COUNTERS = {
    RowKind.ADD: "rows_added",
    RowKind.UPDATE: "rows_updated",
    RowKind.CONFLICT: "rows_conflict",
}


def _record_rejection(
    log: ImportLog, row: SheetRow, kind: RowKind, error: BusinessRuleViolation
) -> None:
    """반영 때 BR 위반으로 쓰지 못한 행을 거부로 기록하고 수를 옮긴다 (B20261221084755-03).

    A04-01: 미리보기 뒤 다른 가져오기가 같은 키를 넣으면 반영 때에야 위반이 난다. 조용히
    건너뛰지 않고 행 번호·BR·사유를 남긴다. 그 행을 세던 수(새 행·수정·충돌)에서 하나를 빼
    거부로 옮기므로 rows_total 과 변화 없음 수는 그대로다. 미리보기에서 이미 거부로 남긴
    행은 다시 적지 않는다.
    """
    if log.issues.filter(row_number=row.row_number, kind=ImportIssue.Kind.REJECTED).exists():
        return
    _issue(log, row, ImportIssue.Kind.REJECTED, error.br_id, error.message)
    counter = _COUNTERS[kind]
    setattr(log, counter, max(getattr(log, counter) - 1, 0))
    log.rows_rejected += 1


def ensure_preview(log: ImportLog) -> None:
    """지금 DB 에서 아직 미리보기인지 본다. 아니면 BR-27 위반 (T-17, BR-27).

    B20261221084755-03 A04-03: API-C07 이 보관 파일을 읽기 전에 먼저 부른다.
    """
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
    B20261221084755-03 A04-01: 반영 때 BR 위반으로 쓰지 못한 행은 거부로 기록하고 센다.
    """
    ensure_preview(log)
    _ensure_seen(form, sheet, choices)
    log.backup_name = backup(Backup.Reason.IMPORT).file_name
    source = IMPORT_SOURCE_PREFIX + log.file_name
    with transaction.atomic():
        _claim(log)
        _ensure_seen(form, sheet, choices)
        received = _received_sources(sheet)
        for row in sheet.rows:
            kind, error = _apply_row(form, row, choices.pick(row.row_number), source, received)
            if error is not None:
                _record_rejection(log, row, kind, error)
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


class _Kept(NamedTuple):
    """되돌리기가 바꾸지 않는 행들 (T-21, G2-01 A06-04)."""

    backups: list[Backup]
    app_info: list[AppInfo]


def _kept_rows() -> _Kept:
    """되돌리기 전에 남길 행을 읽어 둔다 (T-21, G2-01 A06-04)."""
    return _Kept(list(Backup.objects.all()), list(AppInfo.objects.all()))


@transaction.atomic
def _keep_history(kept: _Kept) -> None:
    """백업 목록과 앱 정보는 되돌리지 않는다 (T-21, AC-15.7, G2-01 A06-04).

    되돌리기 전 백업도 목록에 남아야 한다. 앱 정보는 백업을 만든 옛 앱이 아니라 지금 실행 중인
    앱의 것이다. 시작할 때만 기록하므로 여기서 지키지 않으면 다시 시작할 때까지 옛 값이 보인다.
    """
    Backup.objects.all().delete()
    AppInfo.objects.all().delete()
    for item in [*kept.backups, *kept.app_info]:
        # raw 저장이라 created_at 이 지금 시각으로 바뀌지 않는다.
        item.save_base(raw=True, force_insert=True)


_CHECK_ALIAS = "backup_check"


def unknown_migrations(path: Path) -> frozenset[tuple[str, str]]:
    """SQLite 파일에 적용됐지만 이 앱이 모르는 마이그레이션 (B20261221084755-01, A05-03).

    더 새 버전의 앱이 만든 DB 인지 가리는 데 쓴다. 지금 DB 와 같은 종류의 연결을 읽기 전용으로
    따로 만들어 ORM 쿼리를 그 연결로 돌린다. 연결 목록에 올리지 않아 다른 요청과 섞이지 않는다.
    django_migrations 표가 없거나 읽지 못하면 DatabaseError 를 낸다.
    """
    known = frozenset(MigrationLoader(connection, ignore_no_migrations=True).disk_migrations)
    settings_dict = {
        **connection.settings_dict,
        "NAME": f"{path.resolve().as_uri()}?mode=ro",
        "OPTIONS": {"uri": True},
    }
    reader = type(connections[DEFAULT_DB_ALIAS])(settings_dict, alias=_CHECK_ALIAS)
    try:
        recorder = MigrationRecorder(reader)
        if not recorder.has_table():
            raise DatabaseError("django_migrations 표가 없습니다.")
        query = recorder.Migration.objects.values_list("app", "name").query
        applied = frozenset(
            (app, name) for app, name in query.get_compiler(connection=reader).results_iter()
        )
    finally:
        reader.close()
    return applied - known


def _ensure_not_newer(path: Path) -> None:
    """백업이 더 새 버전의 앱이 만든 것이면 되돌리지 않는다 (B20261221084755-01, A05-03)."""
    try:
        unknown = unknown_migrations(path)
    except DatabaseError as error:
        raise RestoreFailed("백업 파일을 읽지 못해 되돌리지 않았습니다.") from error
    if unknown:
        raise RestoreFailed(
            "더 새 버전의 앱이 만든 백업이라 되돌릴 수 없습니다. 새 버전 앱에서 되돌리세요."
        )


def restore_backup(item: Backup, data_dir: Path, app_version: str, now: datetime) -> Backup:
    """지금 상태를 백업한 뒤 item 으로 되돌린다 (T-21, API-C05, BR-25, AC-15.7).

    돌려주는 값은 되돌리기 전에 만든 백업이다. 옛 버전 백업이면 마이그레이션까지 적용한다.
    더 새 버전 앱의 백업이면 지금 상태를 백업하기 전에 거부한다 (B20261221084755-01, A05-03).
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
            _ensure_not_newer(target)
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
    kept = _kept_rows()
    try:
        _load_database(target)
        call_command("migrate", interactive=False, verbosity=0)
        _keep_history(kept)
    except Exception as error:
        try:
            _load_database(before)
            _keep_history(kept)
        except Exception as second:
            raise RestoreIncomplete(
                "되돌리다 실패했고 원래 데이터로도 돌아오지 못했습니다. 앱을 끄고 "
                f"backups 폴더의 {before.name} 파일을 보관한 뒤 담당자에게 알리세요."
            ) from second
        raise RestoreFailed("되돌리지 못했습니다. 지금 데이터는 그대로입니다.") from error


def sync_app_info(build: Mapping[str, str | int], now: datetime) -> AppInfo:
    """앱 정보 행을 지금 실행 중인 앱에 맞춘다 (T-21, API-C01, AC-17.4).

    G2-01 A06-04: 시작할 때 한 번만 부른다(apps.core.startup). 화면·API 는 읽기만 한다.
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


def install_id(data_dir: Path, new_id: Callable[[], uuid.UUID] = uuid.uuid4) -> str:
    """이 설치의 고유 ID. 첫 실행 때 데이터 폴더에 만들고 그 뒤로는 읽는다 (G2-01, K-07).

    컴퓨터 이름은 PC 마다 같을 수 있어 PC 를 가리는 값으로 쓰지 않는다. 반쯤 쓴 파일이 남지
    않게 임시 파일에 쓴 뒤 바꿔 끼운다. 내용이 UUID 가 아니면(손상) 새로 만든다. 새 ID 는 다른
    PC 로 보이므로 충돌로 묻는 안전한 쪽이다.
    """
    path = data_dir / INSTALL_ID_FILE
    with contextlib.suppress(OSError):
        found = as_install_id(path.read_text(encoding="utf-8").strip())
        if found:
            return found
    value = str(new_id())
    data_dir.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{INSTALL_ID_FILE}.{value}.tmp")
    temp.write_text(value, encoding="utf-8")
    os.replace(temp, path)
    return value


def this_pc(data_dir: Path, computer_name: str) -> PcIdentity:
    """이 PC: 설치 ID 와 사람이 읽을 컴퓨터 이름 (G2-01, K-07). 이름은 어댑터가 넘긴다."""
    return PcIdentity(install_id(data_dir), computer_name)
