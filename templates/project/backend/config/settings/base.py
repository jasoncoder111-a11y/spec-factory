"""공통 설정 (T-16, 아키텍처 §6). 환경 변수 없이도 동작한다."""

import json
import secrets
import sys
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
# 묶인 앱(PyInstaller)은 화면·고지 파일을 패키지 안쪽 폴더에 둔다 (아키텍처 §4)
REPO_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR.parent))

# 앱 이름: 미들웨어가 그리는 오류 화면의 머리글에 쓴다 (G2-01 S4)
APP_NAME = "{{project}}"
# 앱 버전: 백업 파일명·앱 정보에 쓴다 (T-17, ERD §5.3)
APP_VERSION = "0.1.0"
# 엑셀 양식 버전. 열 이름이 바뀌는 모델 변경 때 올린다 (API-C01, BR-26).
# 업무 앱의 양식은 모두 이 값을 쓴다 (G2-01 A03-07).
FORM_VERSION = 1
# 빌드 커밋·반입 묶음 해시는 묶인 앱에서 release.json 이 채운다 (packaged.py, API-C01, T-28).
COMMIT_SHA = ""
BUNDLE_SHA256 = ""
# 오픈소스 고지: 정보 화면과 THIRD_PARTY_NOTICES.txt 의 같은 원본 (API-C02)
NOTICES_FILE = REPO_DIR / "packaging" / "notices.json"

# 엑셀 업로드 크기 상한 (T-17, 7-cli-spec §7: 기본 20MB, 설정 가능).
EXCEL_UPLOAD_MAX_BYTES = 20 * 1024 * 1024
# 충돌 선택은 행마다 입력 하나다. 엑셀 행 상한(50,000)만큼 한 번에 보낼 수 있어야 한다 (AC-16.4).
DATA_UPLOAD_MAX_NUMBER_FIELDS = 51_000
# 쓰기 요청이 앞선 쓰기를 기다리는 최대 초. 넘으면 503 (B20261221084755-01, A05-02).
WRITE_LOCK_TIMEOUT = 60


def database(data_dir: Path) -> dict[str, dict[str, Any]]:
    """데이터 폴더 안 SQLite 파일 설정."""
    return {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": data_dir / "data.sqlite3",
            # 검사와 저장 사이에 다른 요청이 끼지 못하게 시작할 때 쓰기 잠금을 잡는다.
            # 잠긴 DB 를 5초가 아니라 30초까지 기다린다. WRITE_LOCK_TIMEOUT 보다 짧아야 한다
            # (B20261221084755-01, A03-03).
            "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 30},
        }
    }


def release_info(path: Path) -> dict[str, str]:
    """build.ps1 이 묶인 앱에 넣은 릴리스 정보 (T-28, F-17, AC-17.4).

    파일이 없거나 깨졌거나 형식이 다르면 빈 dict. 앱은 그대로 뜨고 정보 화면은 "없음"을 보인다.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError, ValueError:
        return {}
    if not isinstance(data, dict) or data.get("schema") != "sf.release-info.v1":
        return {}
    if not all(isinstance(data.get(key), str) for key in ("version", "commit", "bundle_sha256")):
        return {}
    return {key: value for key, value in data.items() if isinstance(value, str)}


def secret_key(data_dir: Path) -> str:
    """PC마다 첫 실행 때 만든 비밀 키를 데이터 폴더에서 읽는다 (아키텍처 §6)."""
    path = data_dir / "secret_key"
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    data_dir.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(50)
    path.write_text(key, encoding="utf-8")
    return key


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "apps.core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    # 쓰기 요청을 하나씩 처리한다. CSRF·뷰를 감싸게 그 앞에 둔다 (B20261221084755-01, A05-02).
    "apps.core.middleware.WriteLockMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [REPO_DIR / "frontend" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ko-kr"
TIME_ZONE = "Asia/Seoul"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [REPO_DIR / "frontend" / "static"]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "{{project}} API",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # 기본 후처리는 선택지를 따로 빼며 이름을 지어내 스웨거 문서와 어긋난다.
    # 문서처럼 속성 안에 그대로 둔다 (T-21, 검사 12).
    "POSTPROCESSING_HOOKS": [],
    # PATCH 입력을 따로 만들면 필수인 row_version 이 선택으로 적힌다 (T-21).
    "COMPONENT_SPLIT_PATCH": False,
}
