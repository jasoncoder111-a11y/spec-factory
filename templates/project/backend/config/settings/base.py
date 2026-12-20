"""공통 설정 (T-16, 아키텍처 §6). 환경 변수 없이도 동작한다."""

import secrets
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = BASE_DIR.parent

# 앱 버전: 백업 파일명·앱 정보에 쓴다 (T-17, ERD §5.3)
APP_VERSION = "0.1.0"
# 엑셀 양식 버전. 열 이름이 바뀌는 모델 변경 때 올린다 (API-C01, BR-26)
FORM_VERSION = 1
# 빌드 커밋·반입 묶음 해시·오픈소스 고지 파일은 반입 묶음 빌드가 채운다 (API-C01, API-C02, T-28)
COMMIT_SHA = ""
BUNDLE_SHA256 = ""
NOTICES_FILE = REPO_DIR / "packaging" / "notices.json"

# 엑셀 업로드 크기 상한 (T-17, 7-cli-spec §7: 기본 20MB, 설정 가능).
EXCEL_UPLOAD_MAX_BYTES = 20 * 1024 * 1024
# 충돌 선택은 행마다 입력 하나다. 엑셀 행 상한(50,000)만큼 한 번에 보낼 수 있어야 한다 (AC-16.4).
DATA_UPLOAD_MAX_NUMBER_FIELDS = 51_000


def database(data_dir: Path) -> dict[str, dict[str, Any]]:
    """데이터 폴더 안 SQLite 파일 설정."""
    return {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": data_dir / "data.sqlite3",
        }
    }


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
