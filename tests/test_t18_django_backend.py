"""T-18 DjangoBackend 어댑터와 문서-코드 동기화 관문 테스트 (실제 템플릿 복사본).

관련: T-18, F-08, AC-08.1~08.3, ERD §7, PRD §7.2 검사 11·12, BR-22.
일부러 어긋낸 복사본으로 관문이 실패하는지, 문서를 고치면 통과하는지 확인한다.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from sf.adapters.django_backend import BackendInspectionError, DjangoBackend
from sf.adapters.project_files import TemplateProjectFiles
from sf.gate.domain import DocSyncReport, render_schema_sql
from sf.gate.services import check_doc_sync

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = ROOT / "templates" / "project"
PROJECT = "edu-record"
DOC_NAMES = {"7-swagger.json": "7-swagger.json", "schema.sql": "schema.sql", "6-erd.md": "6-erd.md"}

RECORDS_MODELS = '''"""수강 기록 모델."""

from django.db import models

from apps.core.models import BaseRecord


class Record(BaseRecord):
    """ENT-02 수강 기록. 관련: FR-03, BR-02."""

    title = models.CharField(max_length=50)
'''
RECORDS_APPS = """from django.apps import AppConfig


class RecordsConfig(AppConfig):
    name = "apps.records"
"""


def _copy(target: Path) -> Path:
    TemplateProjectFiles(TEMPLATE_ROOT).create(target, PROJECT)
    return target


def _docs(project: Path) -> dict[str, str]:
    return {
        name: (project / "docs" / file).read_text(encoding="utf-8")
        for name, file in DOC_NAMES.items()
    }


def _check(project: Path, ents: set[str]) -> DocSyncReport:
    backend = DjangoBackend(project / "backend")
    return check_doc_sync(backend, _docs(project), ents)


def _make_drifted(project: Path) -> None:
    backend = project / "backend"
    app = backend / "apps" / "records"
    (app / "migrations").mkdir(parents=True)
    (app / "__init__.py").write_text("", encoding="utf-8")
    (app / "migrations" / "__init__.py").write_text("", encoding="utf-8")
    (app / "apps.py").write_text(RECORDS_APPS, encoding="utf-8")
    (app / "models.py").write_text(RECORDS_MODELS, encoding="utf-8")
    base = backend / "config" / "settings" / "base.py"
    text = base.read_text(encoding="utf-8")
    patched = text.replace('    "apps.core",\n', '    "apps.core",\n    "apps.records",\n')
    assert patched != text
    base.write_text(patched, encoding="utf-8")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("DJANGO_SETTINGS_MODULE", None)
    done = subprocess.run(
        [sys.executable, "manage.py", "makemigrations", "records"],
        cwd=backend,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, done.stderr


@pytest.fixture
def fresh(tmp_path: Path) -> Path:
    return _copy(tmp_path / PROJECT)


@pytest.fixture
def drifted(tmp_path: Path) -> Path:
    project = _copy(tmp_path / PROJECT)
    _make_drifted(project)
    return project


def test_new_project_doc_sync_passes_without_creating_dev_db(fresh: Path) -> None:
    """T-18, AC-08.1: 새 프로젝트는 pass 이고 dev DB 를 만들지 않는다."""
    report = _check(fresh, set())
    assert report.findings == ()
    assert report.verdict == "pass"
    assert not (fresh / "backend" / ".data" / "data.sqlite3").exists()


def test_template_schema_sql_equals_rendered_migration_result(fresh: Path) -> None:
    """T-18, ERD §7: docs/schema.sql 은 마이그레이션 결과의 render 형식과 같다."""
    backend = DjangoBackend(fresh / "backend")
    expected = render_schema_sql(backend.schema())
    assert (fresh / "docs" / "schema.sql").read_text(encoding="utf-8") == expected


def test_backend_inspector_returns_core_models_and_caches(fresh: Path) -> None:
    """T-18: core 모델 4개 정보를 주고, 세 메서드가 한 번의 실행 결과를 쓴다."""
    backend = DjangoBackend(fresh / "backend")
    tables = {m.db_table for m in backend.models() if m.app == "core"}
    assert {"core_app_info", "core_import_log", "core_import_issue", "core_backup"} <= tables
    assert backend.models() is backend.models()
    assert backend.openapi() is backend.openapi()
    names = {e.name for e in backend.schema()}
    assert "core_app_info" in names
    assert not any(n.startswith("sqlite_") for n in names)


def test_backend_inspector_django_failure_raises_inspection_error(tmp_path: Path) -> None:
    """T-18: Django 를 띄울 수 없으면 BackendInspectionError."""
    (tmp_path / "manage.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
    with pytest.raises(BackendInspectionError):
        DjangoBackend(tmp_path).models()


def test_drifted_copy_without_doc_fix_fails_on_schema_and_erd(drifted: Path) -> None:
    """T-18, AC-08.1·08.3: 모델만 더하고 문서를 안 고치면 fail."""
    report = _check(drifted, {"ENT-02"})
    assert report.verdict == "fail"
    related = [f for f in report.findings if f.check_no == 12 and "records_record" in f.target]
    assert len(related) >= 2  # schema 항목과 ERD 항목
    assert any(f.target.startswith("table") for f in related)
    assert not any(f.check_no == 11 for f in report.findings)


def test_drifted_copy_without_spec_ent_has_trace_finding(drifted: Path) -> None:
    """T-18, 검사 11: 명세에 ENT-02 가 없으면 추적성 finding."""
    report = _check(drifted, set())
    assert any(f.check_no == 11 for f in report.findings)


def test_drifted_copy_passes_after_docs_are_updated(drifted: Path) -> None:
    """T-18, AC-08.3: 같은 변경에서 문서를 고치면 pass."""
    backend = DjangoBackend(drifted / "backend")
    docs = drifted / "docs"
    (docs / "schema.sql").write_text(render_schema_sql(backend.schema()), encoding="utf-8")
    erd = docs / "6-erd.md"
    erd.write_text(
        erd.read_text(encoding="utf-8") + "\n`records_record` 수강 기록\n", encoding="utf-8"
    )
    report = _check(drifted, {"ENT-02"})
    schema_erd = [f for f in report.findings if f.check_no == 12 and "records" in f.target]
    assert schema_erd == []
