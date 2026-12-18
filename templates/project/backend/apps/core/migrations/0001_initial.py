import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="AppInfo",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("app_version", models.CharField(max_length=20)),
                ("commit_sha", models.CharField(max_length=40)),
                ("bundle_sha256", models.CharField(blank=True, max_length=64)),
                ("schema_version", models.PositiveIntegerField()),
                ("form_version", models.PositiveIntegerField()),
                ("installed_at", models.DateTimeField()),
            ],
            options={
                "db_table": "core_app_info",
            },
        ),
        migrations.CreateModel(
            name="Backup",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("file_name", models.CharField(max_length=255)),
                (
                    "reason",
                    models.CharField(
                        choices=[
                            ("migration", "Migration"),
                            ("import", "Import"),
                            ("restore", "Restore"),
                            ("manual", "Manual"),
                        ],
                        max_length=10,
                    ),
                ),
                ("app_version", models.CharField(max_length=20)),
                ("size_bytes", models.PositiveBigIntegerField()),
                ("sha256", models.CharField(max_length=64)),
            ],
            options={
                "db_table": "core_backup",
            },
        ),
        migrations.CreateModel(
            name="ImportLog",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("file_name", models.CharField(max_length=255)),
                ("form_name", models.CharField(max_length=100)),
                ("form_version", models.PositiveIntegerField()),
                ("source_pc", models.CharField(max_length=100)),
                ("rows_total", models.PositiveIntegerField(default=0)),
                ("rows_added", models.PositiveIntegerField(default=0)),
                ("rows_updated", models.PositiveIntegerField(default=0)),
                ("rows_rejected", models.PositiveIntegerField(default=0)),
                ("rows_conflict", models.PositiveIntegerField(default=0)),
                ("backup_name", models.CharField(blank=True, max_length=255)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("preview", "Preview"),
                            ("applied", "Applied"),
                            ("cancelled", "Cancelled"),
                        ],
                        default="preview",
                        max_length=10,
                    ),
                ),
            ],
            options={
                "db_table": "core_import_log",
            },
        ),
        migrations.CreateModel(
            name="ImportIssue",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("row_number", models.PositiveIntegerField()),
                ("record_id", models.UUIDField(blank=True, null=True)),
                (
                    "kind",
                    models.CharField(
                        choices=[("rejected", "Rejected"), ("conflict", "Conflict")],
                        max_length=10,
                    ),
                ),
                ("br_id", models.CharField(blank=True, max_length=20)),
                ("message", models.TextField()),
                ("resolution", models.CharField(blank=True, max_length=20)),
                (
                    "import_log",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="issues",
                        to="core.importlog",
                    ),
                ),
            ],
            options={
                "db_table": "core_import_issue",
            },
        ),
    ]
