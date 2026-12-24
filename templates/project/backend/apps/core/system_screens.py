"""찍은 업무 앱이 함께 쓰는 백업·되돌리기 화면과 정보 화면. 시범 앱에서 점검한 화면을 옮겼다."""

import platform
import uuid
from collections.abc import Callable

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import URLPattern, path
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from apps.core.domain import BackupFailed, NoticesUnreadable, RestoreFailed, RestoreIncomplete
from apps.core.selectors import current_app_info, find_backup, list_backups, read_notices
from apps.core.services import BACKUP_KEEP, create_backup, restore_backup, this_pc

BACKUPS, ABOUT = "backups", "about"
_REASONS = {
    "migration": "업그레이드 전",
    "import": "가져오기 전 자동",
    "restore": "되돌리기 전 자동",
    "manual": "직접 백업",
}
_RESTORE_FAILED = "되돌리지 못했습니다. 지금 데이터는 그대로입니다."


class SystemScreens:
    """page 는 메뉴가 있는 틀에 화면을 그려 주는 함수다."""

    def __init__(self, page: Callable[..., HttpResponse]) -> None:
        self._page = page

    def urls(self) -> list[URLPattern]:
        """업무 자료의 주소와 겹치지 않게 system/ 아래에 둔다."""
        post = require_http_methods(["POST"])
        return [
            path("system/backups", require_GET(self.backups), name=BACKUPS),
            path("system/backups/new", post(self.back_up), name="backup-new"),
            path("system/backups/<uuid:backup_id>/restore", post(self.restore), name="restore"),
            path("system/about", require_GET(self.about), name=ABOUT),
        ]

    def backups(self, request: HttpRequest) -> HttpResponse:
        """데이터 폴더와 백업 목록."""
        found = [{"item": b, "reason": _REASONS.get(b.reason, b.reason)} for b in list_backups()]
        return self._page(
            request,
            "backups",
            BACKUPS,
            data_dir=str(settings.DATA_DIR),
            backups=found,
            keep=BACKUP_KEEP,
        )

    def back_up(self, request: HttpRequest) -> HttpResponse:
        """지금 상태를 백업한다."""
        try:
            create_backup("manual", settings.DATA_DIR, settings.APP_VERSION, timezone.now())
        except BackupFailed as error:
            messages.error(request, str(error))
        else:
            messages.success(request, "지금 상태를 백업했습니다.")
        return redirect(BACKUPS)

    def restore(self, request: HttpRequest, backup_id: uuid.UUID) -> HttpResponse:
        """고른 시점으로 되돌린다. 지금 상태는 먼저 백업된다."""
        item = find_backup(backup_id)
        if item is None:
            raise Http404("백업이 없습니다.")
        try:
            restore_backup(item, settings.DATA_DIR, settings.APP_VERSION, timezone.now())
        except RestoreFailed as error:
            messages.error(request, _restore_failed_message(error))
        else:
            messages.success(request, "선택한 시점으로 되돌렸습니다.")
        return redirect(BACKUPS)

    def about(self, request: HttpRequest) -> HttpResponse:
        """버전과 오픈소스 고지. 고지 파일이 깨졌으면 그 까닭을 보인다."""
        notices, notices_error = [], ""
        try:
            notices = read_notices(settings.NOTICES_FILE)
        except NoticesUnreadable as error:
            notices_error = str(error)
        return self._page(
            request,
            "about",
            ABOUT,
            info=current_app_info(),
            pc=this_pc(settings.DATA_DIR, platform.node()),
            notices=notices,
            notices_error=notices_error,
        )


def _restore_failed_message(error: RestoreFailed) -> str:
    """까닭이 기본 문장과 다르면 덧붙인다. 데이터가 그대로가 아니면 까닭만 보인다."""
    reason = str(error)
    if isinstance(error, RestoreIncomplete) or _RESTORE_FAILED in reason:
        return reason
    return f"{_RESTORE_FAILED} {reason}"
