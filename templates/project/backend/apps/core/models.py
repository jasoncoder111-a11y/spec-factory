# backend/apps/core/models.py (공장 템플릿이 생성, 에이전트 수정 금지)
"""공통 추상 모델과 공통 테이블 (ERD §5.1·§6, T-16). 보호 파일 (BR-21, 아키텍처 §3.3)."""

import uuid

from django.db import models


class BaseRecord(models.Model):
    """모든 업무 테이블의 공통 열 (ERD §5.1). 관련: AC-16.1, AC-16.3, AC-16.4, AC-16.8."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_source = models.CharField(max_length=255, default="manual")
    row_version = models.PositiveIntegerField(default=1)
    is_deleted = models.BooleanField(default=False)

    class Meta:
        abstract = True


class AppInfo(models.Model):
    """앱 정보 행 하나 (ERD §6 core_app_info). 관련: AC-17.4, WF-S06."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    app_version = models.CharField(max_length=20)
    commit_sha = models.CharField(max_length=40)
    bundle_sha256 = models.CharField(max_length=64, blank=True)
    schema_version = models.PositiveIntegerField()
    form_version = models.PositiveIntegerField()
    installed_at = models.DateTimeField()

    class Meta:
        db_table = "core_app_info"


class ImportLog(models.Model):
    """엑셀 가져오기 한 번의 기록 (ERD §6 core_import_log). 관련: WF-S03."""

    class Status(models.TextChoices):
        PREVIEW = "preview"
        APPLIED = "applied"
        CANCELLED = "cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    file_name = models.CharField(max_length=255)
    form_name = models.CharField(max_length=100)
    form_version = models.PositiveIntegerField()
    source_pc = models.CharField(max_length=100)
    rows_total = models.PositiveIntegerField(default=0)
    rows_added = models.PositiveIntegerField(default=0)
    rows_updated = models.PositiveIntegerField(default=0)
    rows_rejected = models.PositiveIntegerField(default=0)
    rows_conflict = models.PositiveIntegerField(default=0)
    backup_name = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PREVIEW)

    class Meta:
        db_table = "core_import_log"


class ImportIssue(models.Model):
    """거부·충돌 행, 오류 목록 엑셀의 원본 (ERD §6 core_import_issue). 관련: AC-16.2, WF-S04."""

    class Kind(models.TextChoices):
        REJECTED = "rejected"
        CONFLICT = "conflict"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    import_log = models.ForeignKey(ImportLog, on_delete=models.PROTECT, related_name="issues")
    row_number = models.PositiveIntegerField()
    record_id = models.UUIDField(null=True, blank=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    br_id = models.CharField(max_length=20, blank=True)
    message = models.TextField()
    resolution = models.CharField(max_length=20, blank=True)

    class Meta:
        db_table = "core_import_issue"


class Backup(models.Model):
    """백업 목록과 되돌리기 (ERD §6 core_backup). 관련: AC-15.7, WF-S05, BR-25."""

    class Reason(models.TextChoices):
        MIGRATION = "migration"
        IMPORT = "import"
        RESTORE = "restore"
        MANUAL = "manual"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    file_name = models.CharField(max_length=255)
    reason = models.CharField(max_length=10, choices=Reason.choices)
    app_version = models.CharField(max_length=20)
    size_bytes = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)

    class Meta:
        db_table = "core_backup"
