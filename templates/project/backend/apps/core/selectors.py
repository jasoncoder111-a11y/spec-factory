"""core 조회 (T-17, API-C07, API-C08). 가져오기 기록을 읽는다."""

import uuid

from apps.core.models import ImportLog


def find_import_log(log_id: uuid.UUID) -> ImportLog | None:
    """id 로 가져오기 기록을 찾는다. 없으면 None (T-17, API-C07, API-C08)."""
    return ImportLog.objects.filter(id=log_id).first()
