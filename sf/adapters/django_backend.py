"""생성 시스템 Django 백엔드 조회 어댑터: BackendInspector 구현 (T-18, F-08, ERD §7).

백엔드 폴더에서 Python 을 한 번 실행해 빈 임시 SQLite 에 마이그레이션을 적용하고
sqlite_schema·OpenAPI(drf-spectacular)·apps.* 모델 정보를 JSON 으로 받는다.
개발 DB(backend/.data/data.sqlite3)는 건드리지 않는다.
"""

from __future__ import annotations

import json
import os

# 셸 없이 현재 Python 과 고정 스크립트만 부른다(인자는 리스트). 그래서 B404·B603 경고를 끈다.
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sf.adapters.process import ProcessLimitExceeded, run_in
from sf.gate.domain import ModelInfo, SchemaEntry

SETTINGS_MODULE = "config.settings.dev"
TIMEOUT_SECONDS = 600
STDERR_TAIL = 2000

INSPECT_SCRIPT = """
import json, sqlite3, sys
from django.conf import settings
settings.DATABASES["default"]["NAME"] = sys.argv[1]
import django
django.setup()
from django.apps import apps
from django.core.management import call_command
from drf_spectacular.generators import SchemaGenerator
call_command("migrate", verbosity=0, interactive=False)
with sqlite3.connect(sys.argv[1]) as con:
    rows = con.execute(
        "SELECT type, name, sql FROM sqlite_schema"
        " WHERE name NOT LIKE 'sqlite_%' AND sql IS NOT NULL"
    ).fetchall()
openapi = json.loads(
    json.dumps(SchemaGenerator().get_schema(request=None, public=True), default=str)
)
models = [
    [m._meta.app_label, m.__name__, m._meta.db_table, m.__doc__ or ""]
    for m in apps.get_models()
    if m.__module__.startswith("apps.")
]
print(json.dumps({"schema": rows, "openapi": openapi, "models": models}))
"""


class BackendInspectionError(Exception):
    """Django 백엔드를 띄우거나 조회하지 못했다 (T-18)."""


class DjangoBackend:
    """backend_dir(manage.py 가 있는 폴더)의 Django 프로젝트를 조회한다. 결과는 첫 호출 때 캐시."""

    def __init__(self, backend_dir: Path) -> None:
        self._dir = backend_dir
        self._loaded: tuple[dict[str, Any], list[SchemaEntry], list[ModelInfo]] | None = None

    def openapi(self) -> Mapping[str, Any]:
        return self._load()[0]

    def schema(self) -> list[SchemaEntry]:
        return self._load()[1]

    def models(self) -> list[ModelInfo]:
        return self._load()[2]

    def _load(self) -> tuple[dict[str, Any], list[SchemaEntry], list[ModelInfo]]:
        if self._loaded is None:
            data = self._inspect()
            schema = [SchemaEntry(t, n, s) for t, n, s in data["schema"]]
            models = [ModelInfo(a, n, t, d) for a, n, t, d in data["models"]]
            self._loaded = (data["openapi"], schema, models)
        return self._loaded

    def _inspect(self) -> dict[str, Any]:
        env = {
            **os.environ,
            "PYTHONPATH": str(self._dir),
            "DJANGO_SETTINGS_MODULE": SETTINGS_MODULE,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        with tempfile.TemporaryDirectory(prefix="sf-docsync-") as tmp:
            db = str(Path(tmp) / "inspect.sqlite3")
            command = [sys.executable, "-c", INSPECT_SCRIPT, db]
            try:
                done = run_in(command, self._dir, TIMEOUT_SECONDS, env)
            except ProcessLimitExceeded as exc:
                raise BackendInspectionError(str(exc)) from exc
            except subprocess.TimeoutExpired as exc:
                raise BackendInspectionError(f"시간 초과 ({TIMEOUT_SECONDS}초)") from exc
        if done.returncode != 0:
            raise BackendInspectionError(done.stderr[-STDERR_TAIL:])
        lines = done.stdout.strip().splitlines()
        if not lines:
            raise BackendInspectionError("조회 결과가 비어 있음")
        result: dict[str, Any] = json.loads(lines[-1])
        return result
