"""core 조회 (T-17, T-21, API-C02~C08). 가져오기 기록·백업 목록·고지 파일을 읽는다."""

import json
import uuid
from pathlib import Path
from typing import Any

from django.db.models import QuerySet

from apps.core.models import Backup, ImportLog


def find_import_log(log_id: uuid.UUID) -> ImportLog | None:
    """id 로 가져오기 기록을 찾는다. 없으면 None (T-17, API-C07, API-C08)."""
    return ImportLog.objects.filter(id=log_id).first()


def list_backups() -> QuerySet[Backup]:
    """백업 목록, 최근 것부터. 10개 제한은 백업을 만들 때 지킨다 (T-21, API-C03, AC-15.7)."""
    return Backup.objects.order_by("-created_at", "-file_name")


def find_backup(backup_id: uuid.UUID) -> Backup | None:
    """id 로 백업을 찾는다. 없으면 None (T-21, API-C05)."""
    return Backup.objects.filter(id=backup_id).first()


def read_notices(path: Path) -> list[dict[str, Any]]:
    """오픈소스 고지 파일(name·version·license·text 목록)을 읽는다 (T-21, API-C02, AC-17.4).

    파일은 반입 묶음 빌드(T-28)가 만든다. 개발 중처럼 아직 없으면 빈 목록이다.
    """
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))
