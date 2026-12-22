"""core 조회 (T-17, T-21, API-C02~C08). 가져오기 기록·백업 목록·고지 파일을 읽는다."""

import json
import uuid
from pathlib import Path
from typing import Any

from django.db.models import QuerySet

from apps.core.domain import NoticesUnreadable
from apps.core.models import AppInfo, Backup, ImportLog

NOTICES_BROKEN = "오픈소스 고지 파일을 읽지 못했습니다. 앱을 다시 설치하거나 담당자에게 알리세요."
NOTICE_KEYS = ("name", "version", "license")


def find_import_log(log_id: uuid.UUID) -> ImportLog | None:
    """id 로 가져오기 기록을 찾는다. 없으면 None (T-17, API-C07, API-C08)."""
    return ImportLog.objects.filter(id=log_id).first()


def list_backups() -> QuerySet[Backup]:
    """백업 목록, 최근 것부터. 10개 제한은 백업을 만들 때 지킨다 (T-21, API-C03, AC-15.7)."""
    return Backup.objects.order_by("-created_at", "-file_name")


def find_backup(backup_id: uuid.UUID) -> Backup | None:
    """id 로 백업을 찾는다. 없으면 None (T-21, API-C05)."""
    return Backup.objects.filter(id=backup_id).first()


def current_app_info() -> AppInfo | None:
    """시작할 때 기록한 앱 정보. 아직 없으면 None (T-21, G2-01 A06-04, API-C01)."""
    return AppInfo.objects.first()


def _is_notice(item: object) -> bool:
    """고지 한 줄의 모양: name·version·license 는 글자, text 는 없거나 글자 (G2-01, A11-01)."""
    if not isinstance(item, dict):
        return False
    required = all(isinstance(item.get(key), str) for key in NOTICE_KEYS)
    return required and isinstance(item.get("text", ""), str)


def read_notices(path: Path) -> list[dict[str, Any]]:
    """오픈소스 고지 파일(name·version·license·text 목록)을 읽는다 (T-21, API-C02, AC-17.4).

    파일은 반입 묶음 빌드(T-28)가 만든다. 개발 중처럼 아직 없으면 빈 목록이다.
    G2-01 A11-01: 있는데 읽지 못하거나 모양이 틀리면 빈 목록으로 삼키지 않고 NoticesUnreadable.
    """
    if not path.is_file():
        return []
    try:
        notices = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise NoticesUnreadable(NOTICES_BROKEN) from error
    if not isinstance(notices, list) or not all(_is_notice(item) for item in notices):
        raise NoticesUnreadable(NOTICES_BROKEN)
    return notices
