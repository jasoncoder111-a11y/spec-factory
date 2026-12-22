"""T-16 생성 시스템 백엔드 템플릿 테스트.

관련: T-16, F-01, ERD §5~§6, 아키텍처 §3.3·§7.2, BR-24, BR-29.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
템플릿 안 Django 명령은 복사본 backend 에서 subprocess 로 돌린다.
"""

from __future__ import annotations

import ast
import configparser
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from sf.adapters.project_files import SKIPPED_DIRS, TemplateProjectFiles

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = ROOT / "templates" / "project"
TEMPLATE_BACKEND = TEMPLATE_ROOT / "backend"
PROJECT = "edu-record"

STRUCTURE = [
    "manage.py",
    "config/__init__.py",
    "config/urls.py",
    "config/wsgi.py",
    "config/dev_wsgi.py",
    "config/settings/__init__.py",
    "config/settings/base.py",
    "config/settings/dev.py",
    "config/settings/packaged.py",
    "apps/__init__.py",
    "apps/core/__init__.py",
    "apps/core/apps.py",
    "apps/core/models.py",
    "apps/core/middleware.py",
    "apps/core/startup.py",
    "apps/core/migrations/__init__.py",
    "apps/core/migrations/0001_initial.py",
    "requirements/base.txt",
]

TABLE_COLUMNS: dict[str, list[str]] = {
    "core_app_info": [
        "id",
        "app_version",
        "commit_sha",
        "bundle_sha256",
        "schema_version",
        "form_version",
        "installed_at",
    ],
    "core_import_log": [
        "id",
        "created_at",
        "file_name",
        "form_name",
        "form_version",
        "source_pc",
        "rows_total",
        "rows_added",
        "rows_updated",
        "rows_rejected",
        "rows_conflict",
        "backup_name",
        "status",
    ],
    "core_import_issue": [
        "id",
        "import_log_id",
        "row_number",
        "record_id",
        "kind",
        "br_id",
        "message",
        "resolution",
    ],
    "core_backup": [
        "id",
        "created_at",
        "file_name",
        "reason",
        "app_version",
        "size_bytes",
        "sha256",
    ],
}

BASE_RECORD_FIELDS = {
    "id",
    "created_at",
    "updated_at",
    "updated_source",
    "row_version",
    "is_deleted",
}


def _copy_template(target: Path) -> Path:
    TemplateProjectFiles(TEMPLATE_ROOT).create(target, PROJECT)
    return target / "backend"


def _run(
    args: list[str], cwd: Path, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("DJANGO_SETTINGS_MODULE", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        args, cwd=cwd, env=env, capture_output=True, text=True, timeout=180, check=False
    )


def _manage(backend: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run([sys.executable, "manage.py", *args], backend)


@pytest.fixture(scope="module")
def backend(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """공유 복사본. 읽기·migrate 용 (파일 구조는 바꾸지 않는다)."""
    return _copy_template(tmp_path_factory.mktemp("t16") / PROJECT)


def _text_files(base: Path) -> list[Path]:
    """템플릿 파일 (공장에서 도구를 돌려 생긴 캐시는 뺀다, 복사기와 같은 규칙)."""
    return [
        p
        for p in sorted(base.rglob("*"))
        if p.is_file() and not SKIPPED_DIRS & set(p.relative_to(base).parts)
    ]


# ---------------------------------------------------------------- 구조


def test_template_backend_structure_has_required_files() -> None:
    """T-16, 아키텍처 §7.2: 백엔드 뼈대 파일이 모두 있다."""
    missing = [rel for rel in STRUCTURE if not (TEMPLATE_BACKEND / rel).is_file()]
    assert missing == []


def test_template_source_has_no_build_artifacts() -> None:
    """T-16: 템플릿 원본에 __pycache__·sqlite3·.data 가 없다."""
    found = [
        p.relative_to(TEMPLATE_ROOT).as_posix()
        for p in TEMPLATE_ROOT.rglob("*")
        if p.name in {"__pycache__", ".data"} or p.suffix == ".sqlite3"
    ]
    assert found == []
    assert (TEMPLATE_BACKEND / "manage.py").is_file()


def test_coverage_gate_measures_core_too() -> None:
    """G2-05(시범 G2-01 K-10): 커버리지 80%는 업무 앱과 apps/core 에 함께 적용한다."""
    config = tomllib.loads((TEMPLATE_BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    omit = config["tool"]["coverage"]["run"]["omit"]
    assert not [item for item in omit if item.startswith("apps/core")]


def test_busy_page_does_not_need_a_base_template() -> None:
    """G2-05(시범 G2-01 S4): 쓰기 잠금 503 화면은 템플릿에 없는 base.html 에 기대지 않는다."""
    page = TEMPLATE_ROOT / "frontend" / "templates" / "503.html"
    text = page.read_text(encoding="utf-8")
    assert "{% extends" not in text
    assert "{{ message }}" in text


def test_manage_py_default_settings_is_dev() -> None:
    """T-16: manage.py 기본 설정 모듈은 config.settings.dev."""
    text = (TEMPLATE_BACKEND / "manage.py").read_text(encoding="utf-8")
    assert "config.settings.dev" in text


# ---------------------------------------------------------------- 완료 조건 1


def test_manage_check_exits_zero_without_warnings(backend: Path) -> None:
    """T-16 완료 조건 1: manage.py check 가 경고 없이 통과."""
    result = _manage(backend, "check")
    assert result.returncode == 0, result.stderr
    assert "System check identified no issues" in result.stderr + result.stdout


def test_makemigrations_check_reports_no_changes(backend: Path) -> None:
    """T-16 완료 조건 1: 모델과 마이그레이션이 일치한다."""
    result = _manage(backend, "makemigrations", "--check", "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr


def test_migrate_creates_common_tables_with_columns(backend: Path) -> None:
    """T-16 완료 조건 1, ERD §5.1: 공통 테이블 4개와 열이 만들어진다."""
    result = _manage(backend, "migrate")
    assert result.returncode == 0, result.stdout + result.stderr
    db = backend / ".data" / "data.sqlite3"
    assert db.is_file()
    with sqlite3.connect(db) as conn:
        for table, expected in TABLE_COLUMNS.items():
            info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
            assert info, f"테이블 없음: {table}"
            columns = {row[1]: row[2] for row in info}
            assert set(expected) <= set(columns), (table, set(expected) - set(columns))
            assert columns["id"].lower() == "char(32)", (table, columns["id"])


def _base_record_class() -> ast.ClassDef:
    tree = ast.parse((TEMPLATE_BACKEND / "apps/core/models.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "BaseRecord":
            return node
    raise AssertionError("BaseRecord 클래스가 없다")


def test_base_record_declares_common_fields_and_is_abstract() -> None:
    """T-16, ERD §6, BR-29: BaseRecord 공통 필드와 Meta.abstract = True."""
    cls = _base_record_class()
    assigned: set[str] = set()
    abstract = False
    for node in cls.body:
        if isinstance(node, ast.Assign):
            assigned |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            assigned.add(node.target.id)
        elif isinstance(node, ast.ClassDef) and node.name == "Meta":
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "abstract" for t in stmt.targets)
                    and isinstance(stmt.value, ast.Constant)
                    and stmt.value.value is True
                ):
                    abstract = True
    assert assigned >= BASE_RECORD_FIELDS, BASE_RECORD_FIELDS - assigned
    assert abstract


def test_core_django_tests_exist_and_pass(backend: Path) -> None:
    """T-16: 템플릿 안 apps/core/tests/unit/ 의 Django 테스트가 통과한다."""
    unit = backend / "apps" / "core" / "tests" / "unit"
    assert list(unit.glob("test_*.py")), "core 단위 테스트 없음"
    result = _manage(backend, "test", "apps.core")
    assert result.returncode == 0, result.stdout + result.stderr


# ---------------------------------------------------------------- 완료 조건 2


def _layer_names(line: str) -> set[str]:
    return {part.strip().strip("()").strip() for part in line.split("|") if part.strip()}


def test_importlinter_declares_core_layers_contract() -> None:
    """T-16 완료 조건 2, 아키텍처 §3.3: apps.core 레이어 계약."""
    parser = configparser.ConfigParser(interpolation=None, comment_prefixes=(";", "#"))
    parser.read(TEMPLATE_BACKEND / ".importlinter", encoding="utf-8")
    roots = parser.get("importlinter", "root_packages").split()
    assert "apps" in roots
    section = parser["importlinter:contract:core-layers"]
    assert section["type"] == "layers"
    assert section["containers"].split() == ["apps.core"]
    lines = [ln.strip() for ln in section["layers"].splitlines() if ln.strip()]
    assert len(lines) == 4
    assert _layer_names(lines[0]) == {"views", "api", "excel", "admin"}
    assert _layer_names(lines[1]) == {"services", "selectors"}
    assert _layer_names(lines[2]) == {"domain"}
    assert _layer_names(lines[3]) == {"models"}


def _lint_imports(backend: Path) -> subprocess.CompletedProcess[str]:
    exe = shutil.which("lint-imports")
    assert exe is not None, "lint-imports 가 설치되어 있어야 한다"
    return _run([exe], backend)


def test_lint_imports_passes_on_template_copy(backend: Path) -> None:
    """T-16 완료 조건 2: 복사본에서 lint-imports 통과."""
    result = _lint_imports(backend)
    assert result.returncode == 0, result.stdout + result.stderr


def test_lint_imports_fails_when_domain_imports_services(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """T-16 완료 조건 2: domain 이 services 를 import 하면 계약 위반."""
    backend = _copy_template(tmp_path_factory.mktemp("t16bad") / PROJECT)
    core = backend / "apps" / "core"
    (core / "domain.py").write_text("from apps.core import services\n", encoding="utf-8")
    (core / "services.py").write_text("", encoding="utf-8")
    result = _lint_imports(backend)
    assert result.returncode != 0, result.stdout


def test_sf_toml_protects_layer_contract_and_models() -> None:
    """T-16 완료 조건 2, BR-29: 보호 파일 등록."""
    data = tomllib.loads((TEMPLATE_ROOT / "sf.toml").read_text(encoding="utf-8"))
    files = data["protect"]["files"]
    assert "backend/.importlinter" in files
    assert "backend/apps/core/models.py" in files


def test_backend_agents_md_forbids_editing_protected_files() -> None:
    """T-16 완료 조건 2: backend/AGENTS.md 에 수정 금지 문구."""
    text = (TEMPLATE_BACKEND / "AGENTS.md").read_text(encoding="utf-8")
    assert ".importlinter" in text
    assert "apps/core" in text
    assert re.search(r"(고치지|수정하지|변경하지)", text)


# ---------------------------------------------------------------- 완료 조건 3


_DUMP = """
import json, django
django.setup()
from django.conf import settings
print(json.dumps({
    "DEBUG": settings.DEBUG,
    "ALLOWED_HOSTS": list(settings.ALLOWED_HOSTS),
    "INSTALLED_APPS": list(settings.INSTALLED_APPS),
    "SCHEMA": settings.REST_FRAMEWORK["DEFAULT_SCHEMA_CLASS"],
    "SECRET_KEY": settings.SECRET_KEY,
    "DB": str(settings.DATABASES["default"]["NAME"]),
}))
"""


def _packaged_settings(backend: Path, local_app_data: Path) -> dict[str, object]:
    result = _run(
        [sys.executable, "-c", _DUMP],
        backend,
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.packaged",
            "LOCALAPPDATA": str(local_app_data),
            "PYTHONPATH": str(backend),
        },
    )
    assert result.returncode == 0, result.stderr
    loaded: dict[str, object] = json.loads(result.stdout.strip().splitlines()[-1])
    return loaded


def test_packaged_settings_open_localhost_only_and_use_user_data_folder(
    backend: Path, tmp_path: Path
) -> None:
    """T-16 완료 조건 3, BR-24: packaged 설정."""
    data_dir = tmp_path / PROJECT
    first = _packaged_settings(backend, tmp_path)
    assert first["DEBUG"] is False
    assert isinstance(first["ALLOWED_HOSTS"], list)
    assert set(first["ALLOWED_HOSTS"]) == {"127.0.0.1", "localhost"}
    apps = first["INSTALLED_APPS"]
    assert isinstance(apps, list)
    for name in ("rest_framework", "drf_spectacular", "apps.core"):
        assert name in apps
    assert first["SCHEMA"] == "drf_spectacular.openapi.AutoSchema"
    assert first["DB"] == str(data_dir / "data.sqlite3")
    key = first["SECRET_KEY"]
    assert isinstance(key, str)
    assert len(key) >= 50
    assert (data_dir / "secret_key").read_text(encoding="utf-8").strip() == key
    second = _packaged_settings(backend, tmp_path)
    assert second["SECRET_KEY"] == key


_PACKAGED_PROBE = """
import logging
import django
django.setup()
from django.test import Client
from django.urls import path
from config import urls

def boom(request):
    raise RuntimeError("probe-cause")

urls.urlpatterns.append(path("boom", boom))
client = Client(raise_request_exception=False, headers={"host": "127.0.0.1"})
for url in ("/static/vendor/htmx/htmx.min.js", "/static/vendor/pretendard/pretendard.css"):
    found = client.get(url)
    assert found.status_code == 200 and b"".join(found.streaming_content), url
assert client.get("/static/vendor/htmx/none.js").status_code == 404
assert client.get("/static/../../backend/manage.py").status_code in (400, 404)
assert client.get("/static/%2e%2e/%2e%2e/backend/manage.py").status_code in (400, 404)
assert client.get("/boom").status_code == 500
logging.shutdown()
"""


def test_packaged_app_serves_static_files_and_logs_errors(backend: Path, tmp_path: Path) -> None:
    """배포 설정에서도 화면 자원을 내려주고, 500 의 원인을 데이터 폴더 logs/ 에 남긴다."""
    env = {**os.environ, "LOCALAPPDATA": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1",
           "DJANGO_SETTINGS_MODULE": "config.settings.packaged"}  # fmt: skip
    done = subprocess.run(
        [sys.executable, "-c", _PACKAGED_PROBE], cwd=backend, env=env, capture_output=True,
        text=True, timeout=120, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    log = (tmp_path / PROJECT / "logs" / "app.log").read_text(encoding="utf-8")
    assert "RuntimeError: probe-cause" in log


def test_spectacular_generates_schema_file(backend: Path, tmp_path: Path) -> None:
    """T-16 완료 조건 3: drf-spectacular 스키마 생성."""
    out = tmp_path / "schema.yml"
    result = _manage(backend, "spectacular", "--file", str(out))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "openapi:" in out.read_text(encoding="utf-8")


_EXTERNAL = re.compile(r"https?://(?!127\.0\.0\.1|localhost)", re.IGNORECASE)


def test_backend_template_has_no_external_addresses() -> None:
    """T-16 완료 조건 3, BR-24: 외부 주소가 없다."""
    files = _text_files(TEMPLATE_BACKEND)
    assert files, "템플릿 백엔드가 비어 있다"
    offenders = [
        p.relative_to(TEMPLATE_BACKEND).as_posix()
        for p in files
        if _EXTERNAL.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_settings_do_not_hardcode_secret_key() -> None:
    """T-16, BR-24: SECRET_KEY 에 상수 문자열을 대입하지 않는다."""
    settings_dir = TEMPLATE_BACKEND / "config" / "settings"
    files = sorted(settings_dir.glob("*.py"))
    assert files, "settings 파일이 없다"
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            targets: list[ast.expr] = []
            value: ast.expr | None = None
            if isinstance(node, ast.Assign):
                targets, value = list(node.targets), node.value
            elif isinstance(node, ast.AnnAssign):
                targets, value = [node.target], node.value
            if any(isinstance(t, ast.Name) and t.id == "SECRET_KEY" for t in targets):
                const = isinstance(value, ast.Constant) and isinstance(value.value, str)
                assert not const, f"{path.name}: SECRET_KEY 상수 대입"
