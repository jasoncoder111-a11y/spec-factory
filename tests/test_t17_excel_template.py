"""T-17 엑셀 교환 모듈(생성 시스템 템플릿) 테스트.

관련: T-17, F-16, AC-16.1~16.8, API-C06~C08, BR-25~27, 검사 12·14.
템플릿 복사본에 시험용 업무 앱(tests/fixtures/t17_records)을 겹쳐 Django 시험을 돌린다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from sf.adapters.django_backend import DjangoBackend
from sf.adapters.project_files import TemplateProjectFiles
from sf.gate.services import check_doc_sync

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = ROOT / "templates" / "project"
FIXTURE_APP = ROOT / "tests" / "fixtures" / "t17_records" / "apps" / "records"
PROJECT = "edu-record"
DOC_NAMES = {"7-swagger.json": "7-swagger.json", "schema.sql": "schema.sql", "6-erd.md": "6-erd.md"}
CORE_PATHS = {
    ("/api/v1/core/info", "get"): "API-C01",
    ("/api/v1/core/notices", "get"): "API-C02",
    ("/api/v1/core/backups", "get"): "API-C03",
    ("/api/v1/core/backups", "post"): "API-C04",
    ("/api/v1/core/backups/{id}/restore", "post"): "API-C05",
    ("/api/v1/core/imports", "post"): "API-C06",
    ("/api/v1/core/imports/{id}/apply", "post"): "API-C07",
    ("/api/v1/core/imports/{id}/issues.xlsx", "get"): "API-C08",
}


def _env() -> dict[str, str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("DJANGO_SETTINGS_MODULE", None)
    return env


def _manage(backend: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=backend,
        env=_env(),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


def _create(target: Path) -> Path:
    TemplateProjectFiles(TEMPLATE_ROOT).create(target, PROJECT)
    return target


@pytest.fixture(scope="module")
def fresh(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _create(tmp_path_factory.mktemp("fresh") / PROJECT)


@pytest.fixture(scope="module")
def with_records(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    project = _create(tmp_path_factory.mktemp("records") / PROJECT)
    backend = project / "backend"
    shutil.copytree(
        FIXTURE_APP, backend / "apps" / "records", ignore=shutil.ignore_patterns("__pycache__")
    )
    base = backend / "config" / "settings" / "base.py"
    text = base.read_text(encoding="utf-8")
    patched = text.replace('    "apps.core",\n', '    "apps.core",\n    "apps.records",\n')
    assert patched != text
    base.write_text(patched, encoding="utf-8")
    done = _manage(backend, "makemigrations", "records")
    assert done.returncode == 0, done.stdout + done.stderr
    yield backend


def test_requirements_pin_openpyxl_and_et_xmlfile() -> None:
    """T-17: openpyxl 3.1.5 와 et-xmlfile 2.0.0 이 고정되어 있다."""
    lines = (
        (TEMPLATE_ROOT / "backend" / "requirements" / "base.txt")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert "openpyxl==3.1.5" in lines
    assert "et-xmlfile==2.0.0" in lines


def test_excel_django_tests_pass_in_template_copy(with_records: Path) -> None:
    """T-17, AC-16.1~16.8, 검사 14: core 단위 시험과 시험용 앱 엑셀 시험이 통과한다."""
    done = _manage(with_records, "test", "apps.core", "apps.records.excel_cases")
    assert done.returncode == 0, done.stdout + done.stderr


def test_core_layers_contract_holds_with_records_app(with_records: Path) -> None:
    """T-17, 아키텍처 §3.3: 엑셀 모듈이 core-layers 계약을 지킨다."""
    exe = Path(sys.executable).parent / "lint-imports"
    done = subprocess.run(
        [str(exe), "--config", ".importlinter"],
        cwd=with_records,
        env={**_env(), "PYTHONPATH": str(with_records)},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_new_project_doc_sync_passes_with_excel_endpoints(fresh: Path) -> None:
    """T-17, 검사 12: 새 프로젝트의 문서-코드 동기화가 pass 이다."""
    backend = DjangoBackend(fresh / "backend")
    docs = {
        name: (fresh / "docs" / file).read_text(encoding="utf-8")
        for name, file in DOC_NAMES.items()
    }
    report = check_doc_sync(backend, docs, set())
    assert report.findings == ()
    assert report.verdict == "pass"


def test_openapi_has_excel_endpoints(fresh: Path) -> None:
    """T-17, T-21, API-C01~C08: 생성된 OpenAPI 에 가져오기 경로가 있다."""
    paths = DjangoBackend(fresh / "backend").openapi()["paths"]
    for (path, method), _ in CORE_PATHS.items():
        assert method in paths.get(path, {}), (path, method)


def test_template_swagger_has_operation_ids(fresh: Path) -> None:
    """T-17, T-21, API-C01~C08: 템플릿 7-swagger.json 의 operationId."""
    swagger = json.loads((fresh / "docs" / "7-swagger.json").read_text(encoding="utf-8"))
    for (path, method), operation_id in CORE_PATHS.items():
        assert swagger["paths"][path][method]["operationId"] == operation_id
