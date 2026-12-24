"""찍은 업무 앱의 엑셀 가져오기 화면: 파일 고르기, 미리보기, 충돌 고르기, 반영.

읽기·검사·반영은 API 와 같은 core 함수를 쓴다. 비품 대여 시범 앱에서 점검한 화면을 옮겼다.
"""

import uuid
from collections.abc import Callable, Mapping
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse, QueryDict
from django.shortcuts import redirect
from django.urls import URLPattern, path, reverse
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.http import require_GET, require_http_methods

from apps.core.domain import (
    BackupFailed,
    BusinessRuleViolation,
    ConflictChanged,
    ConflictChoices,
    ExcelForm,
    FormVersionMismatch,
    SheetData,
    SheetRow,
    UnreadableFile,
)
from apps.core.excel.registry import get_form
from apps.core.excel.views import RESOLUTIONS, ImportUploadSerializer
from apps.core.excel.workbook import has_macro, read_import
from apps.core.models import Backup, BaseRecord, ImportIssue, ImportLog
from apps.core.selectors import find_import_log
from apps.core.services import apply_import, create_backup, preview_import

Page = Callable[..., HttpResponse]
_REJECTED = "rejected"
_MISSING_COLUMNS = "빠진 열: "


class _UploadRejected(Exception):
    """올린 파일을 받을 수 없다. 메시지는 화면에 그대로 보인다."""


def _mismatch_message(form: ExcelForm, error: FormVersionMismatch) -> str:
    """양식 불일치를 사용자가 알아들을 문구로 바꾼다. 버전만 다른 경우를 따로 가린다."""
    actual = str(error.actual)
    if actual.startswith(_MISSING_COLUMNS):
        missing = actual.removeprefix(_MISSING_COLUMNS)
        return (
            f"{form.name} 양식에 필요한 열이 없습니다. 빠진 열: {missing}. "
            "이 시스템에서 내보낸 파일을 그대로 고르세요."
        )
    if actual.isdigit() and actual != str(error.expected):
        return f"이 파일은 양식 v{actual}입니다. 보낸 분께 최신 버전에서 다시 내보내 달라고 하세요."
    return f"{form.name} 양식이 아닙니다. {form.name} 목록에서 내보낸 파일을 고르세요."


def _read_upload(upload: Any, form: ExcelForm) -> tuple[bytes, Any]:
    """올린 파일을 검사하고 읽는다. API-C06과 같은 순서다."""
    given = ImportUploadSerializer(data={"file": upload, "form": form.name})
    if not given.is_valid():
        raise _UploadRejected(str(next(iter(given.errors.values()))[0]))
    data = upload.read()
    if has_macro(data):
        raise _UploadRejected("매크로가 든 파일(xlsm)은 올릴 수 없습니다.")
    try:
        return data, read_import(data, form)
    except FormVersionMismatch as error:
        raise _UploadRejected(_mismatch_message(form, error)) from error
    except UnreadableFile as error:
        raise _UploadRejected(str(error)) from error


def _create_import(request: HttpRequest, form: ExcelForm) -> uuid.UUID:
    """미리보기 기록을 만들고 파일을 보관한다. 받을 수 없으면 _UploadRejected."""
    upload = request.FILES.get("file")
    if upload is None:
        raise _UploadRejected("가져올 파일을 고르세요.")
    data, sheet = _read_upload(upload, form)
    log = preview_import(form, sheet, str(upload.name))
    path = settings.DATA_DIR / "imports" / f"{log.id}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return log.id


def _import_issue(issue: Any) -> dict[str, Any]:
    """오류 행 표의 한 줄."""
    return {"row_number": issue.row_number, "message": issue.message, "br_id": issue.br_id}


def _preview_context(log: ImportLog) -> dict[str, Any]:
    """미리보기 화면의 기본 값: 기록, 요약 수, 오류 행."""
    counted = log.rows_added + log.rows_updated + log.rows_rejected + log.rows_conflict
    issues = log.issues.filter(kind=_REJECTED).order_by("row_number")
    return {
        "log": log,
        "unchanged": max(log.rows_total - counted, 0),
        "issues": [_import_issue(issue) for issue in issues],
        "has_problems": bool(log.rows_rejected or log.rows_conflict),
        "issues_url": reverse("core-import-issues", kwargs={"id": log.id}),
    }


_CONFLICT = "conflict"
_NO_VALUE = "-"
_ID_CHUNK = 500
_UNCHOSEN = "고르지 않은 충돌이 있습니다. 모든 충돌에서 하나를 고르세요."
_BAD_CHOICE = "선택한 값이 올바르지 않습니다. 받은 파일 값 쓰기와 내 PC 값 유지 가운데 고르세요."
_FILE_UNREADABLE = "보관한 파일을 읽을 수 없습니다. 다른 파일로 다시 가져오세요."
_GONE_FROM_PC = "내 PC에서 이 행을 찾을 수 없어 받은 파일 값만 보여 드립니다."
_READ_ERRORS = (OSError, ValueError, FormVersionMismatch, UnreadableFile)


class _ImportProblem(Exception):
    """반영할 수 없다. 메시지는 미리보기 화면에 그대로 보인다."""


def _import_form(log: ImportLog) -> ExcelForm:
    """기록의 양식. 등록되지 않았으면 _ImportProblem."""
    try:
        return get_form(log.form_name)
    except KeyError:
        raise _ImportProblem(_FILE_UNREADABLE) from None


def _import_sheet(log: ImportLog, form: ExcelForm) -> SheetData:
    """보관한 파일을 읽는다. 없거나 읽을 수 없으면 _ImportProblem."""
    path = settings.DATA_DIR / "imports" / f"{log.id}.xlsx"
    try:
        return read_import(path.read_bytes(), form)
    except _READ_ERRORS:
        raise _ImportProblem(_FILE_UNREADABLE) from None


def _import_backup(reason: str) -> Backup:
    """반영 전 백업 함수 조립."""
    return create_backup(reason, settings.DATA_DIR, settings.APP_VERSION, timezone.now())


def _conflict_issues(log: ImportLog) -> list[ImportIssue]:
    """충돌 행 이슈, 행 번호 순."""
    return list(log.issues.filter(kind=_CONFLICT).order_by("row_number"))


def _shown(value: object) -> str:
    """표에 보일 값. 비었으면 -."""
    return _NO_VALUE if value is None or value == "" else str(value)


def _local_time(value: Any) -> str:
    """현지 시각 YYYY-MM-DD HH:MM. 없으면 -."""
    return _NO_VALUE if value is None else timezone.localtime(value).strftime("%Y-%m-%d %H:%M")


def _file_shown(form: ExcelForm, row: SheetRow) -> dict[str, str]:
    """받은 파일 값의 표시 이름. 양식의 Column.read 를 저장하지 않은 인스턴스에 쓴다."""
    fields = {f.name: f for f in form.model._meta.get_fields()}
    plain = {
        c.field: row.values[c.field]
        for c in form.columns
        if c.field in fields and not fields[c.field].is_relation
    }
    instance = form.model(**plain)
    shown = {}
    for column in form.columns:
        value = row.values[column.field]
        try:
            shown[column.field] = _shown(
                value if column.field not in plain else column.read(instance)
            )
        except KeyError, AttributeError, ValueError, TypeError:
            shown[column.field] = _shown(value)
    return shown


def _conflict_item(
    form: ExcelForm, issue: ImportIssue, row: SheetRow, current: BaseRecord | None
) -> dict[str, Any]:
    """충돌 행 하나의 화면 값."""
    file_shown = _file_shown(form, row)
    columns = []
    for column in form.columns:
        mine = _shown(column.read(current)) if current is not None else _NO_VALUE
        differs = current is not None and not column.holds(current, row.values[column.field])
        columns.append(
            {
                "header": column.header,
                "mine": mine,
                "file": file_shown[column.field],
                "differs": differs,
            }
        )
    first = form.columns[0]
    return {
        "row_number": issue.row_number,
        "key_label": first.header,
        "key": _shown(first.read(current)) if current is not None else file_shown[first.field],
        "reason": issue.message,
        "columns": columns,
        "mine_time": _local_time(current.updated_at if current is not None else None),
        "file_time": _local_time(row.updated_at),
        "note": "" if current is not None else _GONE_FROM_PC,
        "version": current.row_version if current is not None else None,
    }


def _current_rows(form: ExcelForm, rows: list[SheetRow]) -> dict[uuid.UUID, BaseRecord]:
    """충돌 행의 지금 DB 행을 한 번에 읽는다."""
    relations = [f.name for f in form.model._meta.get_fields() if f.many_to_one]
    ids = [r.record_id for r in rows if r.record_id is not None]
    found = form.model._default_manager.filter(id__in=ids)
    if relations:
        found = found.select_related(*relations)
    return {record.id: record for record in found}


def _conflict_items(log: ImportLog, issues: list[ImportIssue]) -> list[dict[str, Any]]:
    """충돌 행마다 받은 파일 값과 내 PC 값을 모은다. 파일을 읽을 수 없으면 _ImportProblem."""
    form = _import_form(log)
    by_number = {row.row_number: row for row in _import_sheet(log, form).rows}
    if any(issue.row_number not in by_number for issue in issues):
        raise _ImportProblem(_FILE_UNREADABLE)
    rows = [by_number[issue.row_number] for issue in issues]
    current = _current_rows(form, rows)
    return [
        _conflict_item(form, issue, row, current.get(row.record_id) if row.record_id else None)
        for issue, row in zip(issues, rows, strict=True)
    ]


def _seen_text(items: list[dict[str, Any]]) -> str:
    """화면에 보인 내 PC 행의 버전. 행이 많아도 입력 하나로 보낸다."""
    return " ".join(
        f"{item['row_number']}:{item['version']}" for item in items if item["version"] is not None
    )


def _posted_seen(post: QueryDict) -> dict[int, int]:
    """_seen_text 를 되읽는다. 모양이 다르면 _ImportProblem."""
    try:
        pairs = [pair.split(":") for pair in post.get("seen", "").split()]
        return {int(number): int(version) for number, version in pairs}
    except ValueError:
        raise _ImportProblem(_BAD_CHOICE) from None


def _conflict_context(log: ImportLog, selected: dict[int, str]) -> dict[str, Any]:
    """미리보기 화면의 충돌·반영 버튼 값. 충돌이 있을 때만 파일을 읽는다."""
    if log.status != ImportLog.Status.PREVIEW:
        return {"applied": log.status == ImportLog.Status.APPLIED, "can_apply": False}
    count = log.rows_added + log.rows_updated
    issues = _conflict_issues(log)
    try:
        items = _conflict_items(log, issues) if issues else []
    except _ImportProblem as problem:
        return {"can_apply": False, "file_error": str(problem)}
    for item in items:
        item["selected"] = selected.get(item["row_number"], "")
    return {
        "can_apply": True,
        "conflicts": items,
        "seen": _seen_text(items),
        "apply_count": count,
        "apply_disabled": bool(items) or count == 0,
        "nothing_to_apply": not items and count == 0,
    }


def _selected(log: ImportLog, post: QueryDict) -> dict[int, str]:
    """제출된 충돌 선택 가운데 올바른 값만. 다시 그릴 때 선택된 채로 둔다."""
    chosen = {i.row_number: post.get(f"choice-{i.row_number}", "") for i in _conflict_issues(log)}
    return {number: value for number, value in chosen.items() if value in RESOLUTIONS}


def _posted_choices(log: ImportLog, post: QueryDict) -> dict[int, str]:
    """충돌마다 file·mine 선택을 받는다. 빠졌거나 다른 값이면 _ImportProblem."""
    chosen = {i.row_number: post.get(f"choice-{i.row_number}", "") for i in _conflict_issues(log)}
    if any(value and value not in RESOLUTIONS for value in chosen.values()):
        raise _ImportProblem(_BAD_CHOICE)
    if not all(chosen.values()):
        raise _ImportProblem(_UNCHOSEN)
    return chosen


def _apply_inputs(log: ImportLog, post: QueryDict) -> tuple[ExcelForm, SheetData, ConflictChoices]:
    """반영에 쓸 양식·파일·선택. 반영한 기록은 서비스가 BR-27 로 거부하므로 파일을 읽지 않는다."""
    form = _import_form(log)
    if log.status != ImportLog.Status.PREVIEW:
        return (
            form,
            SheetData(log.form_name, log.form_version, log.source_pc, ()),
            ConflictChoices(),
        )
    choices = ConflictChoices(_posted_choices(log, post), _posted_seen(post))
    return form, _import_sheet(log, form), choices


def _snapshot(form: ExcelForm, sheet: SheetData) -> tuple[int, dict[uuid.UUID, int]]:
    """행 수와 파일에 있는 id 들의 row_version. id 는 나눠서 묻는다."""
    manager = form.model._default_manager
    ids = [row.record_id for row in sheet.rows if row.record_id is not None]
    versions: dict[uuid.UUID, int] = {}
    for start in range(0, len(ids), _ID_CHUNK):
        found = manager.filter(id__in=ids[start : start + _ID_CHUNK])
        versions.update(dict(found.values_list("id", "row_version")))
    return manager.count(), versions


def _applied_message(
    log: ImportLog,
    before: tuple[int, dict[uuid.UUID, int]],
    after: tuple[int, dict[uuid.UUID, int]],
) -> str:
    """반영 직전·직후를 비교한 실제 결과 알림."""
    added = after[0] - before[0]
    updated = sum(1 for key, version in before[1].items() if after[1].get(key, version) != version)
    counted = log.rows_added + log.rows_updated + log.rows_rejected + log.rows_conflict
    unchanged = max(log.rows_total - counted, 0)
    skipped = max(log.rows_total - added - updated - unchanged, 0)
    return format_html(
        '가져오기 완료: 새 행 {} · 수정 {} · 건너뜀 {} <a href="{}">자세히</a>',
        added,
        updated,
        skipped,
        reverse("import-preview", kwargs={"log_id": log.id}),
    )


class ImportScreens:
    """화면마다 가져오기 주소 하나와, 모두가 함께 쓰는 미리보기·반영 주소.

    forms 는 화면 path → 양식 이름, needs 는 화면 path → 먼저 가져와야 하는 자료 이름들이다.
    """

    def __init__(
        self, page: Page, forms: Mapping[str, str], needs: Mapping[str, tuple[str, ...]]
    ) -> None:
        self._page = page
        self._forms = forms
        self._needs = needs

    def urls(self) -> list[URLPattern]:
        """가져올 양식이 없으면 주소도 없다."""
        if not self._forms:
            return []
        return [
            *(
                path(f"{name}/import", self._new(name), name=f"{name}-import")
                for name in self._forms
            ),
            path("imports/<uuid:log_id>", require_GET(self.preview), name="import-preview"),
            path(
                "imports/<uuid:log_id>/apply",
                require_http_methods(["POST"])(self.apply),
                name="import-apply",
            ),
        ]

    def _new(self, name: str) -> Callable[..., HttpResponse]:
        def view(request: HttpRequest) -> HttpResponse:
            """파일 고르기. 받아들이면 미리보기로 간다."""
            form, error = get_form(self._forms[name]), ""
            if request.method == "POST":
                try:
                    return redirect("import-preview", log_id=_create_import(request, form))
                except _UploadRejected as rejected:
                    error = str(rejected)
            return self._page(
                request,
                "import_new",
                name,
                422 if error else 200,
                form_name=form.name,
                needs=self._needs.get(name, ()),
                error=error,
            )

        return require_http_methods(["GET", "POST"])(view)

    def _log(self, log_id: uuid.UUID) -> tuple[ImportLog, str]:
        """기록과 그 기록을 만든 화면."""
        log = find_import_log(log_id)
        name = next((n for n, form in self._forms.items() if log and form == log.form_name), "")
        if log is None or not name:
            raise Http404("가져오기 기록이 없습니다.")
        return log, name

    def preview(self, request: HttpRequest, log_id: uuid.UUID) -> HttpResponse:
        """이미 반영한 기록도 그대로 보여 준다."""
        return self._preview(request, *self._log(log_id))

    def _preview(
        self,
        request: HttpRequest,
        log: ImportLog,
        name: str,
        error: str = "",
        selected: dict[int, str] | None = None,
    ) -> HttpResponse:
        """error 가 있으면 반영하지 못한 까닭을 함께 보인다."""
        context = {**_preview_context(log), **_conflict_context(log, selected or {})}
        context |= {"apply_error": error, "import_url": reverse(f"{name}-import")}
        return self._page(request, "import_preview", name, 422 if error else 200, **context)

    def apply(self, request: HttpRequest, log_id: uuid.UUID) -> HttpResponse:
        """반영한다. 실패하면 아무것도 바꾸지 않고 미리보기를 까닭과 함께 다시 그린다."""
        log, name = self._log(log_id)
        try:
            form, sheet, choices = _apply_inputs(log, request.POST)
            before = _snapshot(form, sheet)
            apply_import(log, form, sheet, choices, _import_backup)
        except (_ImportProblem, BackupFailed) as problem:
            chosen = _selected(log, request.POST)
            return self._preview(request, log, name, str(problem), chosen)
        except ConflictChanged as changed:
            kept = _selected(log, request.POST)
            left = {row: pick for row, pick in kept.items() if row not in changed.row_numbers}
            return self._preview(request, log, name, str(changed), left)
        except BusinessRuleViolation as error:
            return self._preview(request, log, name, f"{error.message} ({error.br_id})")
        messages.success(request, _applied_message(log, before, _snapshot(form, sheet)))
        return redirect(f"{name}-list")
